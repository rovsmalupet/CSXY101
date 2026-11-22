"""Run the jeepney simulation with one of two ways of picking up passengers, or compare both.

    python run.py flagdown            # sumo-gui, press play: passengers flag jeepneys down
    python run.py stops               # sumo-gui, press play: jeepneys stop only at the pickup spots
    python run.py stops --nogui       # no window: prints the results at the end
    python run.py compare             # both, without a window, one after the other, side by side
    python run.py compare --end 3600  # only the first hour (simulated seconds), much faster
    python run.py flagdown --log      # also print every flag-down, boarding and drop-off

Both ways have the same roads, jeepneys, other traffic and passengers: the same random times, start
points and destinations by the road (tools/make_demand.py). Only how the passengers get on and off
differs:

  stops     jeepneys stop only at the pickup spots, about every 200 m, and only when someone gets on
            or off there (SUMO's on-demand stops). Passengers walk to the spot nearest them, take
            the first jeepney going their way, get off at the spot nearest where they are going and
            walk the rest.
  flagdown  passengers wait by the road where they are. run.py, a simpler version of the thesis's
            flag-down controller (PASADA starosa_bayan/run.py), makes the jeepneys stop for them:
              * a waiting passenger flags the NEAREST jeepney of a line going their way approaching
                within LOOKAHEAD_M that has a free seat (seats promised to other passengers count as
                taken) and can still stop in time,
              * that jeepney gets two stops: beside the passenger, and where they are going. SUMO
                boards a passenger only onto a jeepney that stops where they are going,
              * a full jeepney drives past. If the flagged jeepney drives past anyway, or the
                passenger gets on another, its stops are cancelled and the next one is flagged,
              * jeepneys stop nowhere else.
            Stops last at least as long as at the spots (STOP_S), plus the same boarding time.

Each run writes output/<way>/: SUMO's tripinfo.xml (every vehicle's trip and every passenger's walks,
wait and ride), stops.xml (every jeepney stop), statistics.xml and summary.json (the numbers it
prints). compare also writes output/comparison.csv.

Any other option goes to SUMO, e.g. python run.py stops --nogui --seed 7
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

if os.environ.get("SUMO_HOME"):
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402
import traci  # noqa: E402
import traci.constants as tc  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
from make_demand import (JEEPNEYS, JEEPNEYS_STOPS, NET, PASSENGERS_FLAGDOWN, PASSENGERS_STOPS,  # noqa: E402
                         STOP_S, STOPS, TRAFFIC, road_lane)

CONFIG = HERE / "jeepney.sumocfg"
POLY = HERE / "network" / "barangays.poly.xml"
OUTPUT = HERE / "output"
LOOKAHEAD_M = 200.0                # flagdown: a waiting passenger flags jeepneys this close (thesis: LOOKAHEAD_M)
WAYS = {                           # the files each way loads on top of jeepney.sumocfg's roads
    "stops": {"routes": [JEEPNEYS_STOPS, TRAFFIC, PASSENGERS_STOPS], "additional": [POLY, STOPS]},
    "flagdown": {"routes": [JEEPNEYS, TRAFFIC, PASSENGERS_FLAGDOWN], "additional": [POLY]},
}
JEEPNEY_VARS = [tc.VAR_ROAD_ID, tc.VAR_ROUTE_INDEX, tc.VAR_LANEPOSITION, tc.VAR_SPEED, tc.VAR_PERSON_NUMBER]


def clock(t):
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


# ------------------------------------------------------------------------------ flagdown
class FlagDown:
    """Makes jeepneys stop for the passengers who flag them down (rules in the module docstring)."""

    def __init__(self, net, log):
        self.log = log
        root = ET.parse(JEEPNEYS).getroot()
        routes = {r.get("id"): r.get("edges").split() for r in root.iter("route")}
        self.route = {f.get("line"): routes[f.get("route")] for f in root.iter("flow")}     # line -> edges
        self.index = {line: {e: k for k, e in enumerate(edges)} for line, edges in self.route.items()}
        self.length, self.start = {}, {}             # line -> each edge's length, where it starts on the route
        for line, edges in self.route.items():
            self.length[line] = [road_lane(net.getEdge(e)).getLength() for e in edges]
            self.start[line] = [sum(self.length[line][:k]) for k in range(len(edges))]
        lane = {}

        def spot(edge, pos):                         # where a jeepney stops: (edge, pos, lane index)
            if edge not in lane:
                lane[edge] = road_lane(net.getEdge(edge)).getIndex()
            return edge, round(pos, 2), lane[edge]

        self.passengers = {}                         # person -> {lines, board, alight}
        for p in ET.parse(PASSENGERS_FLAGDOWN).getroot().iter("person"):
            ride = p.find("ride")
            self.passengers[p.get("id")] = {"lines": set(ride.get("lines").split()),
                                            "board": spot(ride.get("from"), float(p.get("departPos"))),
                                            "alight": spot(ride.get("to"), float(ride.get("arrivalPos")))}
        self.jeepneys = {}                           # jeepney -> its line, while on the road
        self.waiting = {}                            # passenger -> None, in the order they appeared
        self.riding = {}                             # passenger -> jeepney
        self.flagged = {}                            # passenger -> the jeepney they flagged
        self.stop_users = {}                         # (jeepney, edge, pos) -> passengers needing that stop
        self.full_seen = set()                       # (jeepney, passenger): logged once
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
        edge, pos, lane = stop
        key = (veh, edge, pos)
        if key not in self.stop_users:
            traci.vehicle.setStop(veh, edge, pos=pos, laneIndex=lane, duration=STOP_S)
            self.stop_users[key] = set()
        self.stop_users[key].add(pid)

    def release(self, veh, stop, pid, cancel):
        """pid no longer needs that stop. With cancel, the stop is taken off the jeepney unless someone
        else still needs it (sending a stop not reached yet again with duration 0 deletes it)."""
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
        for v in traci.simulation.getArrivedIDList():
            self.jeepneys.pop(v, None)
        for p in traci.simulation.getDepartedPersonIDList():
            if p in self.passengers:
                self.waiting[p] = None
                traci.person.subscribe(p, [tc.VAR_VEHICLE])
        self.cars = traci.vehicle.getAllSubscriptionResults()
        people = traci.person.getAllSubscriptionResults()

        for p in list(self.waiting):                 # got on
            veh = people.get(p, {}).get(tc.VAR_VEHICLE, "")
            if veh:
                self.boarded(p, veh, t)
        for p, veh in list(self.riding.items()):     # got off
            if people.get(p, {}).get(tc.VAR_VEHICLE, "") != veh:
                del self.riding[p]
                self.done_with(veh, self.passengers[p]["alight"], p)
                self.say(t, f"OFF      {p} gets off {veh}")

        promised = Counter(self.flagged.values())
        for p in self.waiting:
            c = self.passengers[p]
            if p in self.flagged:
                veh = self.flagged[p]
                if self.coming(veh, *c["board"][:2]):
                    continue                         # still on its way
                del self.flagged[p]                  # it drove past
                promised[veh] -= 1
                self.release(veh, c["board"], p, cancel=False)
                self.release(veh, c["alight"], p, cancel=True)
                self.count["missed"] += 1
                self.say(t, f"MISSED   {veh} drove past {p}; flagging the next one")
            self.flag(p, c, promised, t)

    def boarded(self, p, veh, t):
        del self.waiting[p]
        self.riding[p] = veh
        c = self.passengers[p]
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
        self.count["boarded"] += 1
        self.say(t, f"ON       {p} gets on {veh} ({self.cars.get(veh, {}).get(tc.VAR_PERSON_NUMBER, '?')} aboard)")

    def flag(self, p, c, promised, t):
        """Flag the nearest jeepney that can take p, if one is coming."""
        edge, pos, lane = c["board"]
        near = []
        for veh, line in self.jeepneys.items():
            if line in c["lines"] and self.coming(veh, edge, pos) and self.roughly_ahead(veh, edge, pos) <= LOOKAHEAD_M:
                d = traci.vehicle.getDrivingDistance(veh, edge, pos, lane)
                if 0 <= d <= LOOKAHEAD_M:
                    near.append((d, veh))
        for d, veh in sorted(near):
            seats, tau, decel = self.type_of(veh)
            if self.cars[veh][tc.VAR_PERSON_NUMBER] + promised[veh] >= seats:
                if (veh, p) not in self.full_seen:
                    self.full_seen.add((veh, p))
                    self.count["full_pass_by"] += 1
                    self.say(t, f"FULL     {veh} passes {p}")
                continue
            speed = self.cars[veh][tc.VAR_SPEED]
            if d <= speed * tau + speed ** 2 / (2 * decel):
                continue                             # too close to stop in time
            try:
                self.book(veh, c["board"], p)
            except traci.TraCIException:
                continue
            try:
                self.book(veh, c["alight"], p)
            except traci.TraCIException:
                self.release(veh, c["board"], p, cancel=True)
                continue
            self.flagged[p] = veh
            promised[veh] += 1
            self.count["flagdowns"] += 1
            self.say(t, f"FLAGDOWN {p} flags {veh} ({d:.0f} m away)")
            return

    def say(self, t, msg):
        if self.log:
            print(f"[{clock(t)}] {msg}")


# ------------------------------------------------------------------------------ one run
def run(way, gui, end, log, sumo_args):
    out = OUTPUT / way
    out.mkdir(parents=True, exist_ok=True)
    files = WAYS[way]
    cmd = [sumolib.checkBinary("sumo-gui" if gui else "sumo"), "-c", str(CONFIG),
           "--route-files", ",".join(str(f) for f in files["routes"]),
           "--additional-files", ",".join(str(f) for f in files["additional"]),
           "--end", str(end), "--no-step-log",
           "--tripinfo-output", str(out / "tripinfo.xml"), "--stop-output", str(out / "stops.xml"),
           "--statistic-output", str(out / "statistics.xml"), *sumo_args]
    controller = FlagDown(sumolib.net.readNet(str(NET)), log) if way == "flagdown" else None
    print(f"\n=== {way}: starting {'sumo-gui' if gui else 'SUMO'}, until {clock(end)} ===", flush=True)
    print(f"SUMO's messages go to {(out / 'sumo.log').relative_to(HERE)}")
    started = time.time()
    port = sumolib.miscutils.getFreeSocketPort()
    with open(out / "sumo.log", "w", encoding="utf-8") as sumo_log:
        sumo = subprocess.Popen(cmd + ["--remote-port", str(port)], stdout=sumo_log, stderr=subprocess.STDOUT)
    traci.init(port)
    if gui:
        print("sumo-gui is open: press the green play button.")
    closed = False
    try:
        while traci.simulation.getTime() < end:
            traci.simulationStep()
            t = traci.simulation.getTime()
            if controller:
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
        summary = summarise(way, out, controller)
    except (ET.ParseError, FileNotFoundError, StopIteration) as e:
        raise SystemExit(f"Could not read SUMO's outputs in {out.relative_to(HERE)} ({e}): see sumo.log there")
    log_text = (out / "sumo.log").read_text(encoding="utf-8", errors="replace")
    summary.update(sumo_warnings=log_text.count("Warning:"), ended=clock(t) if t is not None else "closed early",
                   run_time_s=round(time.time() - started))
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def summarise(way, out, controller):
    """The numbers both ways are compared on, from SUMO's outputs."""
    access, wait, ride, egress, door = [], [], [], [], []
    trips = {"jeepney": [], "other": []}
    tree = ET.parse(out / "tripinfo.xml").getroot()
    for p in tree.iter("personinfo"):
        stages = list(p)
        k = next(i for i, s in enumerate(stages) if s.tag == "ride")
        access.append(sum(float(s.get("duration")) for s in stages[:k] if s.tag == "walk"))
        egress.append(sum(float(s.get("duration")) for s in stages[k + 1:] if s.tag == "walk"))
        wait.append(float(stages[k].get("waitingTime")))
        ride.append(float(stages[k].get("duration")))
        door.append(float(p.get("duration")))
    for v in tree.iter("tripinfo"):
        trips["jeepney" if v.get("vType") == "jeepney" else "other"].append(
            (float(v.get("duration")), float(v.get("timeLoss"))))
    made = [float(s.get("ended")) - float(s.get("started")) for s in ET.parse(out / "stops.xml").getroot().iter("stopinfo")
            if s.get("type") == "jeepney" and s.get("state") != "skippedOnDemand"]
    stats = ET.parse(out / "statistics.xml").getroot()
    persons = stats.find("persons")
    safety = stats.find("safety")
    minutes = lambda xs: round(mean(xs) / 60, 2) if xs else None     # noqa: E731
    return {
        "way": way,
        "passengers": {
            "appeared": int(persons.get("loaded")) if persons is not None else None,
            "arrived": len(door),
            "walk_to_jeepney_min": minutes(access),
            "wait_min": minutes(wait),
            "longest_wait_min": round(max(wait) / 60, 2) if wait else None,
            "ride_min": minutes(ride),
            "walk_from_jeepney_min": minutes(egress),
            "door_to_door_min": minutes(door),
        },
        "jeepneys": {
            "trips": len(trips["jeepney"]),
            "trip_min": minutes([d for d, _ in trips["jeepney"]]),
            "stops": len(made),
            "stop_s": round(mean(made), 1) if made else None,
        },
        "other_traffic": {
            "trips": len(trips["other"]),
            "trip_min": minutes([d for d, _ in trips["other"]]),
            "time_loss_s": round(mean([loss for _, loss in trips["other"]]), 1) if trips["other"] else None,
        },
        "flagdown": dict(controller.count) if controller else None,
        "collisions": int(safety.get("collisions")) if safety is not None else None,
        "teleports": int(stats.find("teleports").get("total")) if stats.find("teleports") is not None else None,
    }


# ------------------------------------------------------------------------------ the table
ROWS = [
    ("Passengers who appeared", "passengers", "appeared"),
    ("Passengers who arrived", "passengers", "arrived"),
    ("Walk to the jeepney (mean, min)", "passengers", "walk_to_jeepney_min"),
    ("Wait by the road (mean, min)", "passengers", "wait_min"),
    ("Wait by the road (longest, min)", "passengers", "longest_wait_min"),
    ("Ride (mean, min)", "passengers", "ride_min"),
    ("Walk from the jeepney (mean, min)", "passengers", "walk_from_jeepney_min"),
    ("Door to door (mean, min)", "passengers", "door_to_door_min"),
    ("Jeepney trips", "jeepneys", "trips"),
    ("Jeepney trip (mean, min)", "jeepneys", "trip_min"),
    ("Jeepney stops", "jeepneys", "stops"),
    ("Jeepney stop (mean, s)", "jeepneys", "stop_s"),
    ("Car and motorcycle trips", "other_traffic", "trips"),
    ("Car and motorcycle trip (mean, min)", "other_traffic", "trip_min"),
    ("Car and motorcycle time loss (mean, s)", "other_traffic", "time_loss_s"),
    ("Flag-downs", "flagdown", "flagdowns"),
    ("Flagged jeepney drove past", "flagdown", "missed"),
    ("Full jeepney drove past", "flagdown", "full_pass_by"),
    ("Collisions (SUMO warnings)", None, "collisions"),
    ("Teleports", None, "teleports"),
    ("SUMO warnings (in sumo.log)", None, "sumo_warnings"),
]


def value(summary, group, key):
    v = summary.get(group) if group else summary
    if group == "flagdown" and v is not None:
        return v.get(key, 0)
    return v.get(key) if isinstance(v, dict) else None


def table(summaries):
    width = max(len(label) for label, *_ in ROWS) + 2
    print("\n" + " " * width + "".join(f"{s['way']:>12s}" for s in summaries))
    for label, group, key in ROWS:
        cells = [value(s, group, key) for s in summaries]
        print(f"{label:<{width}}" + "".join(f"{'-' if c is None else c:>12}" for c in cells))
    print("".join(f"\n{s['way']}: until {s['ended']}, took {s['run_time_s']} s" for s in summaries))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("way", choices=["flagdown", "stops", "compare"], help="how passengers get on and off, or compare both")
    ap.add_argument("--nogui", action="store_true", help="no window (compare never opens one)")
    ap.add_argument("--end", type=int, default=86400, help="simulated seconds (default 86400, a whole day)")
    ap.add_argument("--log", action="store_true", help="flagdown: print every flag-down, boarding and drop-off")
    args, sumo_args = ap.parse_known_args()

    if args.way == "compare":
        summaries = [run(way, False, args.end, args.log, sumo_args) for way in ("stops", "flagdown")]
        table(summaries)
        with open(OUTPUT / "comparison.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["measure"] + [s["way"] for s in summaries])
            for label, group, key in ROWS:
                w.writerow([label] + [value(s, group, key) for s in summaries])
        print(f"Wrote {(OUTPUT / 'comparison.csv').relative_to(HERE)}")
    else:
        table([run(args.way, not args.nogui, args.end, args.log, sumo_args)])


if __name__ == "__main__":
    main()
