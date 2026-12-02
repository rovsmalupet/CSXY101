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
import sumolib
import traci
import traci.constants as tc

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
from make_demand import (JEEPNEYS, JEEPNEYS_STOPS, NET, PASSENGERS_FLAGDOWN, PASSENGERS_STOPS,
                         STOP_S, STOPS, TRAFFIC, road_lane)

CONFIG = HERE / "jeepney.sumocfg"
POLY = HERE / "network" / "barangays.poly.xml"
OUTPUT = HERE / "output"
LOOKAHEAD_M = 200.0
WAYS = {
    "stops": {"routes": [JEEPNEYS_STOPS, TRAFFIC, PASSENGERS_STOPS], "additional": [POLY, STOPS]},
    "flagdown": {"routes": [JEEPNEYS, TRAFFIC, PASSENGERS_FLAGDOWN], "additional": [POLY]},
}
JEEPNEY_VARS = [tc.VAR_ROAD_ID, tc.VAR_ROUTE_INDEX, tc.VAR_LANEPOSITION, tc.VAR_SPEED, tc.VAR_PERSON_NUMBER]


def clock(t):
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


class FlagDown:


    def __init__(self, net, log, jeepneys=JEEPNEYS, passengers=PASSENGERS_FLAGDOWN):
        self.log = log
        root = ET.parse(jeepneys).getroot()
        routes = {r.get("id"): r.get("edges").split() for r in root.iter("route")}
        self.route = {f.get("line"): routes[f.get("route")] for f in root.iter("flow")}
        self.index = {line: {e: k for k, e in enumerate(edges)} for line, edges in self.route.items()}
        self.length, self.start = {}, {}
        for line, edges in self.route.items():
            self.length[line] = [road_lane(net.getEdge(e)).getLength() for e in edges]
            self.start[line] = [sum(self.length[line][:k]) for k in range(len(edges))]
        lane = {}

        def spot(edge, pos):
            if edge not in lane:
                lane[edge] = road_lane(net.getEdge(edge)).getIndex()
            return edge, round(pos, 2), lane[edge]

        self.passengers = {}
        for p in ET.parse(passengers).getroot().iter("person"):
            ride = p.find("ride")
            self.passengers[p.get("id")] = {"lines": set(ride.get("lines").split()),
                                            "board": spot(ride.get("from"), float(p.get("departPos"))),
                                            "alight": spot(ride.get("to"), float(ride.get("arrivalPos")))}
        self.jeepneys = {}
        self.waiting = {}
        self.riding = {}
        self.flagged = {}
        self.stop_users = {}
        self.full_seen = set()
        self.vtype = {}
        self.count = Counter()
        self.cars = {}


    def coming(self, veh, edge, pos):

        s = self.cars.get(veh)
        k = self.index[self.jeepneys[veh]].get(edge) if veh in self.jeepneys else None
        if s is None or k is None or s[tc.VAR_ROUTE_INDEX] > k:
            return False
        if s[tc.VAR_ROUTE_INDEX] < k:
            return True
        return not s[tc.VAR_ROAD_ID].startswith(":") and s[tc.VAR_LANEPOSITION] <= pos + 2.0

    def roughly_ahead(self, veh, edge, pos):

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


    def book(self, veh, stop, pid):
        edge, pos, lane = stop
        key = (veh, edge, pos)
        if key not in self.stop_users:
            traci.vehicle.setStop(veh, edge, pos=pos, laneIndex=lane, duration=STOP_S)
            self.stop_users[key] = set()
        self.stop_users[key].add(pid)

    def release(self, veh, stop, pid, cancel):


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
                pass

    def done_with(self, veh, stop, pid):


        edge, pos, _ = stop
        ahead = self.coming(veh, edge, pos) and self.roughly_ahead(veh, edge, pos) > 1.0
        self.release(veh, stop, pid, cancel=ahead)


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
        self.cars = traci.vehicle.getAllSubscriptionResults() or {}
        people = traci.person.getAllSubscriptionResults() or {}

        for p in list(self.waiting):
            veh = people.get(p, {}).get(tc.VAR_VEHICLE, "")
            if veh:
                self.boarded(p, veh, t)
        for p, veh in list(self.riding.items()):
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
                    continue
                del self.flagged[p]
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
        else:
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
                continue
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


def run(way, gui, end, log, sumo_args, inputs=None, output=None):
    out = Path(output).resolve() if output else OUTPUT / way
    out.mkdir(parents=True, exist_ok=True)
    if inputs:
        inputs = Path(inputs).resolve()
        net = inputs / "network.net.xml"
        base = inputs / "jeepneys.rou.xml"
        passengers = inputs / "passengers_flagdown.rou.xml"
        files = {"routes": [inputs / "jeepneys_stops.rou.xml" if way == "stops" else base,
                            inputs / "traffic.rou.xml", inputs / f"passengers_{way}.rou.xml"],
                 "additional": [POLY, inputs / "jeepney_stops.add.xml"] if way == "stops" else [POLY]}
    else:
        net, base, passengers = NET, JEEPNEYS, PASSENGERS_FLAGDOWN
        files = WAYS[way]
    cmd = [sumolib.checkBinary("sumo-gui" if gui else "sumo"), "-c", str(CONFIG),
           "--net-file", str(net), "--route-files", ",".join(str(f) for f in files["routes"]),
           "--additional-files", ",".join(str(f) for f in files["additional"]),
           "--end", str(end), "--no-step-log", "--tripinfo-output", str(out / "tripinfo.xml"),
           "--stop-output", str(out / "stops.xml"), "--statistic-output", str(out / "statistics.xml"),
           "--error-log", str(out / "sumo-errors.log"),
           *sumo_args]
    controller = FlagDown(sumolib.net.readNet(str(net)), log, base, passengers) if way == "flagdown" else None
    print(f"{way}: simulation until {clock(end)}", flush=True)
    started = time.time()
    with open(out / "sumo.log", "w", encoding="utf-8") as sumo_log:
        if not gui and controller is None:
            subprocess.run(cmd, stdout=sumo_log, stderr=subprocess.STDOUT, check=True)
        else:
            traci.start(cmd, stdout=sumo_log, numRetries=60)
            try:
                while traci.simulation.getTime() < end:
                    traci.simulationStep()
                    t = traci.simulation.getTime()
                    if controller:
                        controller.step(t)
            finally:
                traci.close()
    summary = summarise(way, out, controller)
    log_text = (out / "sumo-errors.log").read_text(encoding="utf-8", errors="replace")
    summary.update(sumo_warnings=log_text.count("Warning:"), ended=clock(end), run_time_s=round(time.time()-started, 2))
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def summarise(way, out, controller):

    access, wait, ride, egress, door, walk_distance = [], [], [], [], [], []
    trips = {"jeepney": [], "other": []}
    tree = ET.parse(out / "tripinfo.xml").getroot()
    for p in tree.iter("personinfo"):
        stages = list(p)
        k = next((i for i, s in enumerate(stages) if s.tag == "ride"), None)
        if k is None or float(stages[k].get("duration", "-1")) < 0:
            continue
        access.append(sum(float(s.get("duration")) for s in stages[:k] if s.tag == "walk"))
        egress.append(sum(float(s.get("duration")) for s in stages[k + 1:] if s.tag == "walk"))
        wait.append(float(stages[k].get("waitingTime")))
        ride.append(float(stages[k].get("duration")))
        door.append(float(p.get("duration")))
        walk_distance.append(sum(float(s.get("routeLength", "0")) for s in stages if s.tag == "walk"))
    for v in tree.iter("tripinfo"):
        trips["jeepney" if v.get("vType") == "jeepney" else "other"].append(
            (float(v.get("duration")), float(v.get("timeLoss"))))
    made = [float(s.get("ended")) - float(s.get("started")) for s in ET.parse(out / "stops.xml").getroot().iter("stopinfo")
            if s.get("type") == "jeepney" and s.get("state") != "skippedOnDemand"]
    stats = ET.parse(out / "statistics.xml").getroot()
    persons = stats.find("persons")
    safety = stats.find("safety")
    minutes = lambda xs: round(mean(xs) / 60, 2) if xs else None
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
            "walk_distance_m": mean(walk_distance),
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
    ("SUMO warnings (in sumo-errors.log)", None, "sumo_warnings"),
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
    ap.add_argument("--inputs", type=Path)
    ap.add_argument("--output", type=Path, default=OUTPUT)
    args, sumo_args = ap.parse_known_args()

    if args.way == "compare":
        summaries = [run(way, False, args.end, args.log, sumo_args, args.inputs, args.output / way) for way in ("stops", "flagdown")]
        table(summaries)
        with open(args.output / "comparison.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["measure"] + [s["way"] for s in summaries])
            for label, group, key in ROWS:
                w.writerow([label] + [value(s, group, key) for s in summaries])
        print(f"Wrote {args.output / 'comparison.csv'}")
    else:
        table([run(args.way, not args.nogui, args.end, args.log, sumo_args, args.inputs, args.output / args.way)])


if __name__ == "__main__":
    main()
