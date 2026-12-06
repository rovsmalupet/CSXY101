"""Run the jeepney simulation: passengers flag jeepneys down, and the jeepneys stop for them.

    python run.py                 # sumo-gui, the morning rush 7:00-10:00 (the roads fill up in a few minutes); press play
    python run.py --nogui         # no window: prints the results at the end
    python run.py --begin 0:00 --end 24:00   # the whole day
    python run.py --end 9:00      # stop at 9:00 instead (a clock time like 9:30, or seconds)
    python run.py --log           # also print every flag-down, boarding and drop-off
    python run.py --no-traffic    # without the counted cars, motorcycles, buses and trucks

The passengers (tools/make_demand.py) are people on the street, who walk to the road and flag a
jeepney there, and riders, aboard jeepneys when they come in. The other traffic is what the thesis's
cameras counted (demand/traffic.rou.xml). run.py makes the jeepneys stop for them,
with a simpler version of the thesis's flag-down controller (PASADA starosa_bayan/run.py):
  * a passenger at the roadside flags the NEAREST jeepney of a line going their way approaching
    within LOOKAHEAD_M that has a free seat (seats promised to other passengers count as taken) and
    can still stop in time,
  * a passenger still walking to the road flags one too, once they walk along its route: the jeepney
    stops beside them and their walk ends there,
  * the boarding AND alighting stops are booked together: SUMO only boards a passenger onto a jeepney
    that stops where they are going (or leaves the map there, for those going out of the area),
  * one jeepney per passenger; if it drives past, or they get on another, its stops are cancelled and
    they flag the next one,
  * a full jeepney drives past,
  * a rider's stop is booked when their jeepney comes in. Those going out of the area need none,
  * jeepneys stop nowhere else. A stop lasts at least STOP_S, plus 2 s for each passenger getting on.

Each run writes output/: SUMO's tripinfo.xml (every vehicle's trip and every passenger's walks, wait
and ride), stops.xml (every jeepney stop), statistics.xml, counts.xml (every vehicle passing where the
cameras counted), sumo.log (SUMO's messages) and summary.json (the numbers it prints).

The traffic counts: the simulation counts every vehicle passing where each camera counted (the
nearest point of its road on the map: make_demand.site_edges), and at the end sets its counts beside
the videos' for each video's minutes the run covered, per direction and class, in vehicles an hour,
with the GEH statistic (GEH < 5 is a good match; thesis: counts.compare). The camera counts a jeepney
as a car, bus or truck, so the simulation's jeepneys, buses and trucks are set against the camera's
buses and trucks together ("large").

Any other option goes to SUMO, e.g. python run.py --nogui --seed 7
"""

import argparse
import json
import math
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

if os.environ.get("SUMO_HOME"):
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402
import traci  # noqa: E402
import traci.constants as tc  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
from make_demand import (JEEPNEYS, LOADED, NET, PASSENGERS, STOP_S, TRAFFIC, kerb, load_counts,  # noqa: E402
                         road_lane, site_edges)
import make_stops  # noqa: E402
import scale_traffic  # noqa: E402

CONFIG = HERE / "jeepney.sumocfg"
POLY = HERE / "network" / "barangays.poly.xml"
SIGNALS = HERE / "network" / "signals.add.xml"
OUTPUT = HERE / "output"
WARMUP_S = 600                     # with --begin, the roads start empty: counts are compared from 10 min later
LOOKAHEAD_M = 200.0                # a passenger flags jeepneys this close (thesis: LOOKAHEAD_M)
CLASS_OF = {"car": "car", "motorcycle": "motorcycle", "bus": "large", "truck": "large", "jeepney": "large"}
CLASSES = ["car", "motorcycle", "large"]
JEEPNEY_VARS = [tc.VAR_ROAD_ID, tc.VAR_ROUTE_INDEX, tc.VAR_LANEPOSITION, tc.VAR_SPEED, tc.VAR_PERSON_NUMBER]
GUI_SETTINGS = """<viewsettings>
    <scheme name="jeepney">
        <vehicles vehicleQuality="2" showBlinker="1" vehicle_exaggeration="2"/>
        <persons person_exaggeration="4" person_minSize="2"/>
    </scheme>
    <delay value="20"/>
</viewsettings>
"""


def clock(t):
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


class FlagDown:
    """Makes jeepneys stop for the passengers who flag them down (rules in the module docstring)."""

    def __init__(self, net, log, passengers=PASSENGERS, loaded=LOADED, stops=False):
        self.log = log
        self.stops = stops                           # designated stops: passengers only flag from their stop
        self.reach = 10.0                            # SUMO boards within ride.stop-tolerance: set once running
        routes, line_route = {}, {}
        for el in ET.parse(JEEPNEYS).getroot():
            if el.tag == "route":
                routes[el.get("id")] = el.get("edges").split()
            elif el.tag == "vehicle":
                line_route[el.get("line")] = el.get("route")
        self.route = {line: routes[r] for line, r in line_route.items()}       # line -> edges
        self.index = {line: {e: k for k, e in enumerate(edges)} for line, edges in self.route.items()}
        self.length, self.start = {}, {}             # line -> each edge's length, where it starts on the route
        for line, edges in self.route.items():
            self.length[line] = [road_lane(net.getEdge(e)).getLength() for e in edges]
            self.start[line] = [sum(self.length[line][:k]) for k in range(len(edges))]
        # where a passenger walking along a line's route can flag its jeepneys: edge -> (from, to)
        self.kerb = {line: {eid: (lo, hi) for eid, lo, hi, _ in kerb(net, edges)} for line, edges in self.route.items()}
        lane = {}

        def spot(edge, pos):                         # where a jeepney stops: (edge, pos, lane index)
            if edge not in lane:
                lane[edge] = road_lane(net.getEdge(edge)).getIndex()
            return edge, round(pos, 2), lane[edge]

        self.spot = spot
        self.passengers = {}                         # person -> {lines, board, alight (None: out of the area)}
        for p in ET.parse(passengers).getroot().iter("person"):
            walk, ride = p.find("walk"), p.find("ride")
            if ride is None:                         # designated stops: walks the whole way
                continue
            out = len(p.findall("walk")) == 1        # no walk after the ride: going out of the area
            self.passengers[p.get("id")] = {"lines": set(ride.get("lines").split()),
                                            "board": spot(ride.get("from"), float(walk.get("arrivalPos"))),
                                            "alight": None if out else spot(ride.get("to"), float(ride.get("arrivalPos")))}
        self.riders = {}                             # jeepney -> the riders it comes in with
        self.rider_stop = {}                         # rider -> where they get off (None: riding out of the area)
        last = {edges[-1] for edges in self.route.values()}
        for p in ET.parse(loaded).getroot().iter("person"):
            ride = p.find("ride")
            self.riders.setdefault(ride.get("lines"), []).append(p.get("id"))
            self.rider_stop[p.get("id")] = (None if ride.get("to") in last
                                            else spot(ride.get("to"), float(ride.get("arrivalPos"))))
        self.jeepneys = {}                           # jeepney -> its line, while on the road
        self.walking = {}                            # passenger -> None, on their way to the road
        self.waiting = {}                            # passenger -> None, at the roadside, in the order they got there
        self.riding = {}                             # passenger or rider -> jeepney
        self.alight = {}                             # passenger or rider -> their stop off the jeepney (or None)
        self.flagged = {}                            # passenger -> the jeepney they flagged
        self.stop_users = {}                         # (jeepney, edge, pos) -> passengers needing that stop
        self.full_seen = set()                       # (jeepney, passenger): counted once
        self.vtype = {}                              # jeepney type -> (seats, reaction time, deceleration)
        self.count = Counter()
        self.cars = {}                               # this step's jeepney positions (subscriptions)

    # --- where the jeepneys are
    def coming(self, veh, edge, pos):
        """Whether veh has still to reach edge@pos on its route (or is stopped there)."""
        s = self.cars.get(veh)
        k = self.index[self.jeepneys[veh]].get(edge) if veh in self.jeepneys else None
        if s is None or k is None or s[tc.VAR_ROUTE_INDEX] > k:
            return False
        if s[tc.VAR_ROUTE_INDEX] < k:
            return True
        return not s[tc.VAR_ROAD_ID].startswith(":") and s[tc.VAR_LANEPOSITION] <= pos + 2.0

    def roughly_ahead(self, veh, edge, pos):
        """Metres veh still drives to edge@pos, leaving out the junctions: never more than the real distance."""
        s, line = self.cars[veh], self.jeepneys[veh]
        ri = s[tc.VAR_ROUTE_INDEX]
        here = self.start[line][ri] + (self.length[line][ri] if s[tc.VAR_ROAD_ID].startswith(":")
                                       else s[tc.VAR_LANEPOSITION])
        return self.start[line][self.index[line][edge]] + pos - here

    def type_of(self, veh):
        t = traci.vehicle.getTypeID(veh)
        if t not in self.vtype:
            self.vtype[t] = (traci.vehicletype.getPersonCapacity(t), traci.vehicletype.getTau(t),
                             traci.vehicletype.getDecel(t))
        return self.vtype[t]

    # --- booking stops
    def book(self, veh, stop, pid):
        if stop is None:                             # riding out of the area: SUMO lets them off at the end
            return
        edge, pos, lane = stop
        key = (veh, edge, pos)
        if key not in self.stop_users:
            traci.vehicle.setStop(veh, edge, pos=pos, laneIndex=lane, duration=STOP_S)
            self.stop_users[key] = set()
        self.stop_users[key].add(pid)

    def release(self, veh, stop, pid, cancel):
        """pid no longer needs that stop. With cancel, the stop is taken off the jeepney unless someone
        else still needs it (sending a stop not reached yet again with duration 0 deletes it)."""
        if stop is None:
            return
        edge, pos, lane = stop
        key = (veh, edge, pos)
        users = self.stop_users.get(key)
        if users is None:
            return
        users.discard(pid)
        if users:
            return
        del self.stop_users[key]
        if cancel:
            try:
                traci.vehicle.setStop(veh, edge, pos=pos, laneIndex=lane, duration=0)
            except traci.TraCIException:
                pass                                 # the jeepney is gone

    def done_with(self, veh, stop, pid):
        """pid got on or off veh, maybe at another passenger's stop close by: drop pid's own stop, and
        cancel it if veh has not reached it yet."""
        if stop is None:
            return
        edge, pos, _ = stop
        ahead = self.coming(veh, edge, pos) and self.roughly_ahead(veh, edge, pos) > 1.0
        self.release(veh, stop, pid, cancel=ahead)

    # --- each step
    def step(self, t):
        for v in traci.simulation.getDepartedIDList():
            line = traci.vehicle.getLine(v)
            if line in self.route:
                self.jeepneys[v] = line
                traci.vehicle.subscribe(v, JEEPNEY_VARS)
                for pid in self.riders.get(v, ()):                   # the riders it comes in with
                    stop = self.rider_stop[pid]
                    traci.person.subscribe(pid, [tc.VAR_VEHICLE])
                    self.riding[pid], self.alight[pid] = v, stop
                    try:
                        self.book(v, stop, pid)
                    except traci.TraCIException:
                        self.count["rider stop not booked"] += 1
                    self.count["riders came in"] += 1
        for v in traci.simulation.getArrivedIDList():
            self.jeepneys.pop(v, None)
        for p in traci.simulation.getDepartedPersonIDList():
            if p in self.passengers:
                self.walking[p] = None
                traci.person.subscribe(p, [tc.VAR_VEHICLE])
                self.count["passengers appeared"] += 1
        self.cars = traci.vehicle.getAllSubscriptionResults()
        people = traci.person.getAllSubscriptionResults()

        for p in list(self.waiting):                 # got on
            veh = people.get(p, {}).get(tc.VAR_VEHICLE, "")
            if veh:
                self.boarded(p, veh, t)
        for p, veh in list(self.riding.items()):     # got off
            if people.get(p, {}).get(tc.VAR_VEHICLE, "") != veh:
                del self.riding[p]
                self.done_with(veh, self.alight.pop(p), p)
                self.say(t, f"OFF      {p} gets off {veh}")

        promised = Counter(self.flagged.values())
        for p in list(self.walking):                 # on their way to the road
            if p not in people:
                continue
            if traci.person.getStage(p).type != tc.STAGE_WALKING:
                del self.walking[p]                  # at their roadside spot
                self.waiting[p] = None
                continue
            if self.stops:
                continue                             # designated stops: no flagging on the way
            c = self.passengers[p]
            spot = self.walking_spot(p, c)
            if spot and self.flag(p, c, spot, promised, t, walking=True):
                traci.person.removeStage(p, 0)       # stop walking: wait here
                c["board"] = spot
                del self.walking[p]
                self.waiting[p] = None
        for p in self.waiting:                       # at the roadside
            c = self.passengers[p]
            if p in self.flagged:
                veh = self.flagged[p]
                if self.coming(veh, *c["board"][:2]):
                    continue                         # still on its way
                del self.flagged[p]                  # it drove past
                promised[veh] -= 1
                self.release(veh, c["board"], p, cancel=False)
                self.release(veh, c["alight"], p, cancel=True)
                self.count["flagged jeepney drove past"] += 1
                self.say(t, f"MISSED   {veh} drove past {p}; flagging the next one")
            self.flag(p, c, c["board"], promised, t)

    def walking_spot(self, p, c):
        """Where to stop for p while they walk, if they walk along the route of a line they can take:
        the nearest place a jeepney can stop on that piece of road, if close enough to board from."""
        edge = traci.person.getRoadID(p)
        for line in sorted(c["lines"]):              # sorted: a set's order changes from run to run
            if edge in self.kerb[line]:
                lo, hi = self.kerb[line][edge]
                pos = traci.person.getLanePosition(p)
                stop = min(max(pos, lo), hi)
                return self.spot(edge, stop) if abs(stop - pos) <= self.reach - 1.0 else None
        return None

    def boarded(self, p, veh, t):
        del self.waiting[p]
        self.riding[p] = veh
        c = self.passengers[p]
        self.alight[p] = c["alight"]
        flagged = self.flagged.pop(p, None)
        if flagged == veh:
            self.done_with(veh, c["board"], p)
        else:                                        # got on a jeepney stopped close by for someone else
            if flagged is not None:
                self.release(flagged, c["board"], p, cancel=True)
                self.release(flagged, c["alight"], p, cancel=True)
            try:
                self.book(veh, c["alight"], p)
            except traci.TraCIException:
                pass
        self.count["got on"] += 1
        self.say(t, f"ON       {p} gets on {veh} ({self.cars.get(veh, {}).get(tc.VAR_PERSON_NUMBER, '?')} aboard)")

    def flag(self, p, c, board, promised, t, walking=False):
        """Flag the nearest jeepney that can take p at board, if one is coming. Whether one was."""
        edge, pos, lane = board
        near = []
        for veh, line in self.jeepneys.items():
            if line in c["lines"] and self.coming(veh, edge, pos) and self.roughly_ahead(veh, edge, pos) <= LOOKAHEAD_M:
                if c["alight"] and not self.roughly_ahead(veh, *c["alight"][:2]) > self.roughly_ahead(veh, edge, pos):
                    continue                         # where they get off must lie further along
                d = traci.vehicle.getDrivingDistance(veh, edge, pos, lane)
                if 0 <= d <= LOOKAHEAD_M:
                    near.append((d, veh))
        for d, veh in sorted(near):
            seats, tau, decel = self.type_of(veh)
            if self.cars[veh][tc.VAR_PERSON_NUMBER] + promised[veh] >= seats:
                if (veh, p) not in self.full_seen:
                    self.full_seen.add((veh, p))
                    self.count["full jeepney drove past"] += 1
                    self.say(t, f"FULL     {veh} passes {p}")
                continue
            speed = self.cars[veh][tc.VAR_SPEED]
            if d <= speed * tau + speed ** 2 / (2 * decel):
                continue                             # too close to stop in time
            try:
                self.book(veh, board, p)
            except traci.TraCIException:
                continue
            try:
                self.book(veh, c["alight"], p)
            except traci.TraCIException:
                self.release(veh, board, p, cancel=True)
                continue
            self.flagged[p] = veh
            promised[veh] += 1
            self.count["flag-downs"] += 1
            if walking:
                self.count["flagged while walking"] += 1
            self.say(t, f"FLAGDOWN {p} flags {veh} ({d:.0f} m away{', while walking' if walking else ''})")
            return True
        return False

    def say(self, t, msg):
        if self.log:
            print(f"[{clock(t)}] {msg}")


# ------------------------------------------------------------------------------ the run
def write_loops(net, sites):
    """output/counts.add.xml: an instant induction loop across every lane of each camera's edge, both
    ways, halfway along it, writing every vehicle passing to output/counts.xml (thesis: counts.write_loops)."""
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by run.py: where the simulation counts traffic, as the cameras did. -->", "<additional>"]
    for site, ways in site_edges(net, sites).items():
        for way, edge in ways.items():
            for lane in edge.getLanes():
                if any(lane.allows(c) for c in ("passenger", "motorcycle", "bus", "truck")):
                    xml.append(f'    <instantInductionLoop id="{site.replace(" ", "_")}|{way}|{lane.getIndex()}" '
                               f'lane="{lane.getID()}" pos="{edge.getLength() / 2:.1f}" file="counts.xml"/>')
    xml.append("</additional>")
    (OUTPUT / "counts.add.xml").write_text("\n".join(xml) + "\n", encoding="utf-8")


def run(gui, end, log, traffic, sumo_args, begin=0, spacing=None, traffic_scale=1.0):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    passengers, loaded, extra = PASSENGERS, LOADED, []
    if spacing:                                      # designated stops every `spacing` m
        folder = make_stops.stops_dir(spacing)
        if not all((folder / f).exists() for f in ("passengers.rou.xml", "jeepneys_loaded.rou.xml",
                                                    "jeepney_stops.add.xml")):
            make_stops.main(spacing)
        passengers, loaded = folder / "passengers.rou.xml", folder / "jeepneys_loaded.rou.xml"
        extra = [folder / "jeepney_stops.add.xml"]
    net = sumolib.net.readNet(str(NET))
    sites = load_counts()
    write_loops(net, sites)
    routes = [loaded, passengers] + ([scale_traffic.make(traffic_scale)] if traffic else [])
    cmd = [sumolib.checkBinary("sumo-gui" if gui else "sumo"), "-c", str(CONFIG),
           "--route-files", ",".join(str(f) for f in routes),
           "--additional-files", ",".join(str(f) for f in [POLY, SIGNALS, OUTPUT / "counts.add.xml"] + extra),
           "--begin", str(begin), "--end", str(end), "--no-step-log",
           "--tripinfo-output", str(OUTPUT / "tripinfo.xml"), "--stop-output", str(OUTPUT / "stops.xml"),
           "--statistic-output", str(OUTPUT / "statistics.xml"), *sumo_args]
    if gui:
        (OUTPUT / "gui-settings.xml").write_text(GUI_SETTINGS, encoding="utf-8")
        cmd += ["--gui-settings-file", str(OUTPUT / "gui-settings.xml")]
    controller = FlagDown(net, log, passengers, loaded, stops=bool(spacing))
    behaviour = f"designated stops every {spacing:g} m" if spacing else "flag-down"
    print(f"Starting {'sumo-gui' if gui else 'SUMO'} ({behaviour}), {clock(begin)} until {clock(end)}"
          f"{(', with the counted traffic' + (f' x {traffic_scale:g}' if traffic_scale != 1 else '')) if traffic else ', without other traffic'}. "
          "SUMO's messages go to output/sumo.log", flush=True)
    started = time.time()
    port = sumolib.miscutils.getFreeSocketPort()
    with open(OUTPUT / "sumo.log", "w", encoding="utf-8") as sumo_log:
        sumo = subprocess.Popen(cmd + ["--remote-port", str(port)], stdout=sumo_log, stderr=subprocess.STDOUT)
    traci.init(port)
    controller.reach = float(traci.simulation.getOption("ride.stop-tolerance"))
    if gui:
        print("sumo-gui is open: press the green play button.")
    closed = False
    try:
        while traci.simulation.getTime() < end:
            traci.simulationStep()
            t = traci.simulation.getTime()
            controller.step(t)
            if not gui and t % 7200 == 0:
                print(f"  {clock(t)} simulated ({time.time() - started:.0f} s)", flush=True)
    except traci.FatalTraCIError:
        closed = True
        print("sumo-gui was closed: stopping early.")
    t = traci.simulation.getTime() if not closed else None
    if not closed:
        traci.close()
    sumo.wait()                                      # SUMO has written its outputs
    try:
        summary = summarise(controller)
        if traffic and t is not None:
            summary["counts"] = compare(sites, t, begin)
    except (ET.ParseError, FileNotFoundError) as e:
        raise SystemExit(f"Could not read SUMO's outputs in output/ ({e}): see output/sumo.log")
    log_text = (OUTPUT / "sumo.log").read_text(encoding="utf-8", errors="replace")
    summary.update(sumo_warnings=log_text.count("Warning:"), ended=clock(t) if t is not None else "closed early",
                   run_time_s=round(time.time() - started), traffic=traffic, behaviour=behaviour,
                   spacing_m=spacing, traffic_scale=traffic_scale if traffic else None)
    (OUTPUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def walked_m(stages):
    """Metres walked in these stages. A walk cut short by a flag-down (removeStage) still reports its whole
    planned routeLength in tripinfo.xml, so each walk counts at most its duration times its walking speed."""
    return sum(min(float(s.get("routeLength")), float(s.get("duration")) * float(s.get("maxSpeed")))
               for s in stages if s.tag == "walk")


def vehicle_stats(trips):
    """Trips, mean travel time (min) and mean speed (km/h, each trip's length over its time) of finished trips."""
    trips = [(float(v.get("duration")), float(v.get("routeLength"))) for v in trips if float(v.get("duration")) > 0]
    return {
        "trips": len(trips),
        "travel_time_min": round(mean([d for d, _ in trips]) / 60, 2) if trips else None,
        "speed_kmh": round(mean([3.6 * m / d for d, m in trips]), 2) if trips else None,
    }


def summarise(controller):
    """The numbers of a run, from SUMO's outputs and the controller's counts."""
    walk_to, wait, ride, walk_from, door, out_trip = [], [], [], [], [], []
    walk_to_m, walk_from_m, walk_total_m, rider_walk_from_m, walk_only_m = [], [], [], [], []
    rider_off, rider_out = 0, 0
    jeepneys, other = [], []
    by_type = defaultdict(list)
    tree = ET.parse(OUTPUT / "tripinfo.xml").getroot()
    for p in tree.iter("personinfo"):
        stages = list(p)
        if p.get("id") in controller.rider_stop:                  # a rider
            if controller.rider_stop[p.get("id")] is None:
                rider_out += 1
            else:
                rider_off += 1
                k = next(i for i, s in enumerate(stages) if s.tag == "ride")
                if k + 1 < len(stages):
                    rider_walk_from_m.append(walked_m(stages[k + 1:]))
            continue
        if not any(s.tag == "ride" for s in stages):           # designated stops: walked the whole way
            walk_only_m.append(walked_m(stages))
            continue
        k = next(i for i, s in enumerate(stages) if s.tag == "ride")
        walk_to.append(sum(float(s.get("duration")) for s in stages[:k] if s.tag == "walk"))
        walk_to_m.append(walked_m(stages[:k]))
        wait.append(float(stages[k].get("waitingTime")))
        ride.append(float(stages[k].get("duration")))
        if k + 1 < len(stages):                                    # got off inside and walked on
            walk_from.append(sum(float(s.get("duration")) for s in stages[k + 1:] if s.tag == "walk"))
            walk_from_m.append(walked_m(stages[k + 1:]))
            walk_total_m.append(walk_to_m[-1] + walk_from_m[-1])
            door.append(float(p.get("duration")))
        else:
            out_trip.append(float(p.get("duration")))
    for v in tree.iter("tripinfo"):
        (jeepneys if v.get("vType") == "jeepney" else other).append((float(v.get("duration")), float(v.get("timeLoss"))))
        by_type[v.get("vType")].append(v)
    made = [float(s.get("ended")) - float(s.get("started")) for s in ET.parse(OUTPUT / "stops.xml").getroot().iter("stopinfo")
            if s.get("type") == "jeepney"]
    stats = ET.parse(OUTPUT / "statistics.xml").getroot()
    safety, teleports = stats.find("safety"), stats.find("teleports")
    minutes = lambda xs: round(mean(xs) / 60, 2) if xs else None     # noqa: E731
    n = controller.count
    metres = lambda xs: round(mean(xs), 1) if xs else None          # noqa: E731
    return {
        # The basis for comparing stop behaviours and spacings:
        # traffic (speed and travel time of private vehicles and jeepneys) and commuters (walking and waiting).
        "optimal_check": {
            "private_cars": vehicle_stats(by_type["car"]),
            "motorcycles": vehicle_stats(by_type["motorcycle"]),
            "private_vehicles": vehicle_stats(by_type["car"] + by_type["motorcycle"]),
            "jeepneys": vehicle_stats(by_type["jeepney"]),
            "passenger_walk_to_the_road_m": metres(walk_to_m),
            "passenger_walk_from_the_jeepney_m": metres(walk_from_m),
            "passenger_walk_total_m": metres(walk_total_m),
            "rider_walk_from_the_jeepney_m": metres(rider_walk_from_m),
            "passenger_wait_min": minutes(wait),
            "walked_the_whole_way": len(walk_only_m),
            "walked_the_whole_way_m": metres(walk_only_m),
        },
        "passengers": {
            "appeared": n["passengers appeared"],
            "got_off_inside": len(door),
            "rode_out_of_the_area": len(out_trip),
            "walk_to_the_road_min": minutes(walk_to),
            "wait_min": minutes(wait),
            "longest_wait_min": round(max(wait) / 60, 2) if wait else None,
            "ride_min": minutes(ride),
            "walk_from_the_jeepney_min": minutes(walk_from),
            "door_to_door_min": minutes(door),
            "until_out_of_the_area_min": minutes(out_trip),
        },
        "riders": {"came_in": n["riders came in"], "got_off_inside": rider_off, "rode_out_of_the_area": rider_out},
        "jeepneys": {
            "trips": len(jeepneys),
            "trip_min": minutes([d for d, _ in jeepneys]),
            "stops": len(made),
            "stop_s": round(mean(made), 1) if made else None,
        },
        "flagdown": {k: n[k] for k in ("flag-downs", "flagged while walking", "flagged jeepney drove past",
                                       "full jeepney drove past")},
        "other_traffic": {"trips": len(other), "trip_min": minutes([d for d, _ in other]),
                          "time_loss_s": round(mean([x for _, x in other]), 1) if other else None},
        "collisions": int(safety.get("collisions")) if safety is not None else None,
        "teleports": int(teleports.get("total")) if teleports is not None else None,
    }


def geh(m, c):
    """GEH of hourly flows m (simulated) and c (counted)."""
    return math.sqrt(2 * (m - c) ** 2 / (m + c)) if m + c else 0.0


def compare(sites, until, begin=0):
    """The simulation's counts (output/counts.xml) beside each video the run covered (begin + WARMUP_S
    to until: the time it reached), over all of a video's clips, per direction (both together where the videos' directions
    are not matched): vehicles an hour per class, with GEH. Printed and returned for summary.json."""
    seen, passed = set(), defaultdict(list)          # (site, direction) -> [(time, class)]
    for _, el in ET.iterparse(OUTPUT / "counts.xml"):
        if el.tag == "instantOut" and el.get("state") == "enter" and el.get("type") in CLASS_OF:
            site, way, _ = el.get("id").split("|")
            if (el.get("vehID"), site, way) not in seen:
                seen.add((el.get("vehID"), site, way))
                passed[(site.replace("_", " "), way)].append((float(el.get("time")), CLASS_OF[el.get("type")]))
        el.clear()
    print("\nTraffic counts: simulated vs video, vehicles an hour (GEH < 5 is a good match)")
    rows, cells, good = [], 0, 0
    for name, site in sites.items():
        by_video = defaultdict(list)
        for v in site["videos"]:
            by_video[v["video"]].append(v)
        for video, clips in by_video.items():
            windows = [(v["start_s"], v["start_s"] + v["length_s"]) for v in clips]
            when = " + ".join(f"{clock(a)[:5]}-{clock(b)[:5]}" for a, b in windows)
            if until < max(b for _, b in windows):
                print(f"  {name} {when}: the run stopped before this video ended")
                continue
            if begin and min(a for a, _ in windows) < begin + WARMUP_S:
                print(f"  {name} {when}: the run began too late for this video (the roads fill up first)")
                continue
            length = sum(b - a for a, b in windows)
            for way in (list(clips[0]["types"]) if site["sided"] else ["both"]):
                both = [way] if site["sided"] else list(clips[0]["types"])
                sim = Counter(c for w in both for t, c in passed[(name, w)] if any(a <= t < b for a, b in windows))
                line = f"  {name} {when} {way:4s}"
                row = {"site": name, "video": video, "when": when, "direction": way, "simulated": {}, "video_count": {},
                       "geh": {}}
                for c in CLASSES + ["all"]:
                    m = (sum(sim.values()) if c == "all" else sim[c]) * 3600 / length
                    o = sum(v["types"][w][t] * v["length_s"] for v in clips for w in both for t in v["types"][w]
                            if c == "all" or CLASS_OF[t] == c) / length
                    g = geh(m, o)
                    row["simulated"][c], row["video_count"][c], row["geh"][c] = round(m), round(o), round(g, 1)
                    line += f"  {c} {m:5.0f} vs {o:5.0f} (GEH {g:4.1f})"
                    if c != "all":
                        cells, good = cells + 1, good + (g < 5)
                print(line)
                rows.append(row)
    if cells:
        print(f"  GEH < 5 in {good} of {cells} direction-class cells ({100 * good / cells:.0f}%; the thesis's target: 85%)")
    return {"rows": rows, "cells": cells, "geh_below_5": good}


ROWS = [
    ("Passengers on the street who appeared", "passengers", "appeared"),
    ("  got off inside the area", "passengers", "got_off_inside"),
    ("  rode out of the area", "passengers", "rode_out_of_the_area"),
    ("  walk to the road (mean, min)", "passengers", "walk_to_the_road_min"),
    ("  wait by the road (mean, min)", "passengers", "wait_min"),
    ("  wait by the road (longest, min)", "passengers", "longest_wait_min"),
    ("  ride (mean, min)", "passengers", "ride_min"),
    ("  walk from the jeepney (mean, min)", "passengers", "walk_from_the_jeepney_min"),
    ("  door to door (mean, min)", "passengers", "door_to_door_min"),
    ("  until out of the area (mean, min)", "passengers", "until_out_of_the_area_min"),
    ("Riders aboard jeepneys coming in", "riders", "came_in"),
    ("  got off inside the area", "riders", "got_off_inside"),
    ("  rode out of the area", "riders", "rode_out_of_the_area"),
    ("Jeepney trips", "jeepneys", "trips"),
    ("  trip (mean, min)", "jeepneys", "trip_min"),
    ("  stops", "jeepneys", "stops"),
    ("  stop (mean, s)", "jeepneys", "stop_s"),
    ("Flag-downs", "flagdown", "flag-downs"),
    ("  while walking to the road", "flagdown", "flagged while walking"),
    ("  flagged jeepney drove past", "flagdown", "flagged jeepney drove past"),
    ("  full jeepney drove past", "flagdown", "full jeepney drove past"),
    ("Cars, motorcycles, buses and trucks", "other_traffic", "trips"),
    ("  trip (mean, min)", "other_traffic", "trip_min"),
    ("  time lost to traffic (mean, s)", "other_traffic", "time_loss_s"),
    ("Collisions (SUMO warnings)", None, "collisions"),
    ("Teleports", None, "teleports"),
    ("SUMO warnings (in sumo.log)", None, "sumo_warnings"),
]

OPTIMAL_ROWS = [
    ("Traffic", None),
    ("  private cars: speed (mean, km/h)", ("private_cars", "speed_kmh")),
    ("  private cars: travel time (mean, min)", ("private_cars", "travel_time_min")),
    ("  motorcycles: speed (mean, km/h)", ("motorcycles", "speed_kmh")),
    ("  motorcycles: travel time (mean, min)", ("motorcycles", "travel_time_min")),
    ("  cars + motorcycles: speed (mean, km/h)", ("private_vehicles", "speed_kmh")),
    ("  cars + motorcycles: travel time (mean, min)", ("private_vehicles", "travel_time_min")),
    ("  jeepneys: speed (mean, km/h)", ("jeepneys", "speed_kmh")),
    ("  jeepneys: travel time (mean, min)", ("jeepneys", "travel_time_min")),
    ("Commuters", None),
    ("  passengers: walk to the jeepney (mean, m)", "passenger_walk_to_the_road_m"),
    ("  passengers: walk from the jeepney (mean, m)", "passenger_walk_from_the_jeepney_m"),
    ("  passengers: walk in all (mean, m)", "passenger_walk_total_m"),
    ("  riders: walk from the jeepney (mean, m)", "rider_walk_from_the_jeepney_m"),
    ("  passengers: wait (mean, min)", "passenger_wait_min"),
    ("  walked the whole way, no stop near (people)", "walked_the_whole_way"),
    ("  walked the whole way (mean, m)", "walked_the_whole_way_m"),
]


def optimal_table(summary):
    check = summary.get("optimal_check") or {}
    width = max(len(label) for label, _ in OPTIMAL_ROWS) + 2
    print(f"\nFor finding the optimal setup ({summary.get('behaviour', 'flag-down')})")
    for label, key in OPTIMAL_ROWS:
        if key is None:
            print(label)
            continue
        v = (check.get(key[0]) or {}).get(key[1]) if isinstance(key, tuple) else check.get(key)
        print(f"{label:<{width}}{'-' if v is None else v:>10}")


def table(summary):
    width = max(len(label) for label, *_ in ROWS) + 2
    print()
    for label, group, key in ROWS:
        v = (summary.get(group) or {}).get(key) if group else summary.get(key)
        print(f"{label:<{width}}{'-' if v is None else v:>10}")
    optimal_table(summary)
    counts = summary.get("counts")
    if counts and counts["cells"]:
        print(f"{'Traffic counts with GEH < 5':<{width}}{counts['geh_below_5']:>7} of {counts['cells']}")
    print(f"\nUntil {summary['ended']}, took {summary['run_time_s']} s. Wrote output/summary.json")


def seconds(text):
    """A time of day as 7:00, 7:30:15 or seconds after midnight."""
    parts = [float(x) for x in text.split(":")]
    if len(parts) == 1:
        return int(parts[0])
    return int(parts[0] * 3600 + parts[1] * 60 + (parts[2] if len(parts) > 2 else 0))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nogui", action="store_true", help="no window")
    ap.add_argument("--begin", type=seconds, default=7 * 3600, help="start at this time of day, e.g. 6:30 (default 7:00, the morning rush)")
    ap.add_argument("--end", type=seconds, default=10 * 3600, help="stop at this time, e.g. 9:30 or 34200 (default 10:00; 24:00 for the whole day)")
    ap.add_argument("--log", action="store_true", help="print every flag-down, boarding and drop-off")
    ap.add_argument("--no-traffic", action="store_true", help="without the counted cars, motorcycles, buses and trucks")
    ap.add_argument("--spacing", type=float, default=None,
                    help="designated stops every this many metres (e.g. 300) instead of flag-down")
    ap.add_argument("--traffic-scale", type=float, default=1.0,
                    help="times the counted traffic, e.g. 1.5 for the stress scenario (default 1: as counted)")
    ap.add_argument("--output", default=None, help="write the run's files to this folder (default output/)")
    args, sumo_args = ap.parse_known_args()
    if args.output:                                  # several runs at once each need their own folder
        global OUTPUT
        OUTPUT = Path(args.output).resolve()
    if args.end <= args.begin:
        ap.error("--end must be after --begin")
    table(run(not args.nogui, args.end, args.log, not args.no_traffic, sumo_args, args.begin, args.spacing,
              args.traffic_scale))


if __name__ == "__main__":
    main()
