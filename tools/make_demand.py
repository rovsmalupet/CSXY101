"""Make the passengers: people on the street who flag jeepneys down, and riders already aboard.

As in the thesis (PASADA starosa_bayan: convert_demand.py, make_background.py):
  * passengers on the street: PASSENGERS_PER_HOUR, at random times all day. Each appears at a random
    point by one of the jeepney roads (their door) and walks along the sidewalk to the nearest
    roadside spot: KERB_MARGIN_M in from either end of a piece of road, as if where their street meets
    the main road. There they flag a jeepney going their way (run.py makes it stop). They go to a
    random point at least MIN_RIDE_M further along: they get off at the roadside spot nearest it and
    walk the rest. OUT_SHARE of them are going out of the area instead: they ride on until the jeepney
    leaves the map,
  * riders: every jeepney comes in with passengers aboard. Each seat is taken with probability
    ENTRY_LOAD x PROFILE[hour] (about half full at the peak, nearly empty at night). A rider gets off
    at a random roadside spot of the line, or (THROUGH_SHARE) rides on out of the area.

Run it after tools/build_from_thesis.py, which writes the roads and jeepneys it reads:

    python tools/make_demand.py

Writes (relative to this project folder):
    demand/passengers.rou.xml        the passengers on the street
    demand/jeepneys_loaded.rou.xml   the jeepneys of demand/jeepneys.rou.xml, each followed by the riders
                                     it comes in with
    demand/traffic.rou.xml           random cars and motorcycles between the road ends. Not loaded unless
                                     python run.py --traffic

Needs SUMO (SUMO_HOME set, for sumolib). Running it again gives the same files: the randomness has a
fixed seed (--seed).
"""

import argparse
import math
import os
import random
import re
import sys
from pathlib import Path

if os.environ.get("SUMO_HOME"):
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
NET = HERE / "network" / "tagapo.net.xml"
JEEPNEYS = HERE / "demand" / "jeepneys.rou.xml"
LOADED = HERE / "demand" / "jeepneys_loaded.rou.xml"
PASSENGERS = HERE / "demand" / "passengers.rou.xml"
TRAFFIC = HERE / "demand" / "traffic.rou.xml"

KERB_MARGIN_M = 10                 # jeepneys stop at least this far from either end of a piece of road (thesis: KERB_MARGIN)
FIRST_M = 60                       # nobody waits in a line's first 60 m: its jeepneys come in at full speed
STOP_S = 15                        # a jeepney stops at least 15 s (thesis: DWELL_S); boarding adds 2 s per passenger (vType)
MIN_RIDE_M = 300                   # nobody rides a jeepney for less than this (thesis: MIN_RIDE, 500 m on its larger map)
PASSENGERS_PER_HOUR = 240          # one new passenger on the street every 15 s on average, all day
OUT_SHARE = 0.3                    # passengers on the street going out of the area
ENTRY_LOAD = 0.5                   # riders: each seat is taken with this x PROFILE[hour] (thesis: JEEPNEY_ENTRY_LOAD)
THROUGH_SHARE = 0.3                # riders who ride on out of the area (thesis: RIDER_THROUGH_SHARE)
PROFILE = [0.10, 0.05, 0.05, 0.05, 0.10, 0.30, 0.70, 1.00, 1.00, 0.93, 0.87, 0.80,   # thesis: BACKGROUND_PROFILE,
           0.83, 0.87, 0.90, 0.93, 0.97, 1.00, 1.00, 0.80, 0.60, 0.40, 0.30, 0.20]   # each hour against the peak
PASSENGER_COLOR = "0,0.8,1"        # light blue in sumo-gui, so they stand out from the yellow jeepneys
VEHICLES_PER_HOUR = 120            # traffic.rou.xml: cars and motorcycles coming in at each road end
MOTORCYCLE_SHARE = 0.7             # the thesis's Balibago count: 40,284 motorcycles to 17,556 cars
END_S = 86400                      # a whole day, as the jeepneys
SEED = 42
SHORT = {"National Highway 1": "N1", "Rizal Boulevard": "RIZ"}
# the thesis's car and motorcycle (its generated/vtypes.add.xml, from make_vtypes.py)
VTYPES = [
    '<vType id="car" vClass="passenger" latAlignment="nice" minGapLat="0.4" color="0.75,0.75,0.75"/>',
    '<vType id="motorcycle" vClass="motorcycle" width="0.75" latAlignment="arbitrary" minGapLat="0.15" '
    'color="0.1,0.9,0.9" guiShape="motorcycle"/>',
]


def road_lane(edge):
    """The rightmost lane jeepneys drive in (lane 0 is the sidewalk)."""
    return next(lane for lane in edge.getLanes() if lane.allows("bus"))


def sidewalk(edge):
    return next(lane for lane in edge.getLanes() if lane.allows("pedestrian"))


def offsets(net, edges):
    """Where each edge of a route starts, in metres along the route, and the route's length."""
    out, total = [], 0.0
    for eid in edges:
        out.append(total)
        total += road_lane(net.getEdge(eid)).getLength()
    return out, total


def load_jeepneys():
    """The jeepney file's text, {route: edges}, {line: route} and [(jeepney, line, depart)]."""
    text = JEEPNEYS.read_text(encoding="utf-8")
    routes = {r: e.split() for r, e in re.findall(r'<route id="([^"]+)" edges="([^"]+)"', text)}
    jeepneys = [(v, line, float(t)) for v, line, t in
                re.findall(r'<vehicle id="([^"]+)"[^>]* line="([^"]+)" depart="([^"]+)"', text)]
    lines = {line: route for route, line in re.findall(r'<vehicle [^>]*route="([^"]+)" line="([^"]+)"', text)}
    return text, routes, lines, jeepneys


# ------------------------------------------------------------------------------ where people stand
def roadside(net, edges):
    """Where along a route people can be by the road: [(edge, from, to, where the edge starts along
    the route)], and the route's length."""
    offs, total = offsets(net, edges)
    out = []
    for k, eid in enumerate(edges):
        e = net.getEdge(eid)
        length = min(road_lane(e).getLength(), sidewalk(e).getLength())
        lo, hi = max(KERB_MARGIN_M, FIRST_M - offs[k]), length - KERB_MARGIN_M
        if hi - lo >= 1:
            out.append((eid, lo, hi, offs[k]))
    return out, total


def kerb(net, edges):
    """Where along a route a jeepney can stop for someone (thesis: kerb_edges): the pieces of road at
    least 2 x KERB_MARGIN_M + 5 m long, but not the first (jeepneys come in there at full speed) nor
    the last (they leave there), and not in the first FIRST_M. [(edge, from, to, where it starts)]."""
    places, _ = roadside(net, edges)
    first, last = edges[0], edges[-1]
    return [(eid, lo, hi, off) for eid, lo, hi, off in places if eid not in (first, last) and hi - lo >= 5]


def spots(net, edges):
    """The roadside spots of a route (thesis: kerb_spots): both ends of each kerb piece, where people
    coming from a side street reach the main road. [(edge, pos, metres along the route)]."""
    return [(eid, round(pos, 2), off + pos) for eid, lo, hi, off in kerb(net, edges) for pos in (lo, hi)]


def pick(rng, places, d_min, d_max):
    """A random point by the road between d_min and d_max metres along the route: (edge, pos, metres along)."""
    parts = [(eid, max(lo, d_min - off), min(hi, d_max - off), off) for eid, lo, hi, off in places]
    parts = [p for p in parts if p[2] > p[1]]
    if not parts:
        return None
    x = rng.uniform(0, sum(b - a for _, a, b, _ in parts))
    for eid, a, b, off in parts:
        if x <= b - a or (eid, a, b, off) == parts[-1]:
            pos = min(a + x, b)
            return eid, pos, off + pos
        x -= b - a


def sidewalk_between(edges, a, b):
    """The edges walked along a route's sidewalk from edge a to edge b, forwards or backwards."""
    i, j = edges.index(a), edges.index(b)
    return edges[i:j + 1] if i <= j else edges[j:i + 1][::-1]


# ------------------------------------------------------------------------------ passengers on the street
def make_passengers(net, routes, lines, rng, per_hour):
    """[(depart, line, door, board, alight or None, destination or None)]: door and destination are
    (edge, pos, metres along), board and alight roadside spots. alight None: going out of the area."""
    places = {line: roadside(net, routes[rid]) for line, rid in lines.items()}
    kerbs = {line: spots(net, routes[rid]) for line, rid in lines.items()}
    out = []
    t = rng.expovariate(per_hour / 3600)
    while t < END_S:
        line = rng.choice(list(lines))
        where, total = places[line]
        door = pick(rng, where, 0, total - MIN_RIDE_M)
        if door is None:
            continue
        board = min(kerbs[line], key=lambda s: abs(s[2] - door[2]))     # the shortest walk to the road
        if rng.random() < OUT_SHARE:
            out.append((t, line, door, board, None, None))
        else:
            later = [s for s in kerbs[line] if s[2] >= board[2] + MIN_RIDE_M]
            dest = pick(rng, where, board[2] + MIN_RIDE_M, total) if later else None
            if dest is None:
                continue                                                 # draw another
            alight = min(later, key=lambda s: abs(s[2] - dest[2]))
            out.append((t, line, door, board, alight, dest))
        t += rng.expovariate(per_hour / 3600)
    return out


def write_passengers(net, routes, lines, passengers):
    """Each passenger walks to their roadside spot, rides any line passing it and then their
    alighting spot (or going out where their line does), and walks to where they are going."""
    index = {line: {eid: k for k, eid in enumerate(routes[rid])} for line, rid in lines.items()}
    offs = {line: offsets(net, routes[rid])[0] for line, rid in lines.items()}
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py: random passengers on the street. Each walks from a random",
           "     point by the road to the nearest roadside spot and flags a jeepney going their way there (run.py",
           "     makes it stop), or on the way if one comes. They get off at the roadside spot nearest where they",
           f"     are going and walk the rest, or ride on out of the area ({OUT_SHARE:.0%} of them). -->",
           "<routes>"]
    for n, (t, line, door, board, alight, dest) in enumerate(passengers):
        edges = routes[lines[line]]
        a = board[0]
        b = alight[0] if alight else edges[-1]
        ride = [ln for ln, ix in index.items() if a in ix and b in ix and ix[a] < ix[b]
                and offs[ln][ix[a]] + board[1] >= FIRST_M and (alight or routes[lines[ln]][-1] == b)]
        end_pos = alight[1] if alight else road_lane(net.getEdge(b)).getLength()
        xml += [f'    <person id="p{n}" depart="{t:.2f}" departPos="{door[1]:.2f}" color="{PASSENGER_COLOR}">',
                f'        <walk edges="{" ".join(sidewalk_between(edges, door[0], a))}" arrivalPos="{board[1]:.2f}"/>',
                f'        <ride from="{a}" to="{b}" arrivalPos="{end_pos:.2f}" lines="{" ".join(ride)}"/>']
        if alight:
            xml.append(f'        <walk edges="{" ".join(sidewalk_between(edges, b, dest[0]))}" arrivalPos="{dest[1]:.2f}"/>')
        xml.append("    </person>")
    xml.append("</routes>")
    PASSENGERS.write_text("\n".join(xml) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------ riders
def write_loaded(net, text, routes, lines, jeepneys, rng):
    """The jeepney file again, each jeepney followed by the riders it comes in with
    (depart="triggered": aboard when it departs; thesis: make_background.write_riders)."""
    seats = int(re.search(r'personCapacity="(\d+)"', text).group(1))
    kerbs = {line: spots(net, routes[rid]) for line, rid in lines.items()}
    riders, through = {}, 0
    for veh, line, depart in jeepneys:
        p = ENTRY_LOAD * PROFILE[int(depart // 3600) % 24]
        mine = []
        for i in range(sum(rng.random() < p for _ in range(seats))):
            if rng.random() < THROUGH_SHARE:
                last = routes[lines[line]][-1]
                edge, pos = last, road_lane(net.getEdge(last)).getLength()
                through += 1
            else:
                edge, pos, _ = rng.choice(kerbs[line])
            mine.append(f'    <person id="{veh}_r{i}" depart="triggered"><ride to="{edge}" arrivalPos="{pos:.2f}" '
                        f'lines="{veh}"/></person>')
        riders[veh] = mine
    body = text[text.index("<routes>") + len("<routes>"):text.index("</routes>")].strip("\n").split("\n")
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py from demand/jeepneys.rou.xml: the same jeepneys, each followed",
           "     by the passengers it comes in with (depart=\"triggered\": aboard when it departs). Each seat is",
           f"     taken with probability {ENTRY_LOAD:g} x the hour's share of the peak. A rider gets off at a random",
           f"     roadside spot of the line (run.py makes the jeepney stop) or rides on out ({THROUGH_SHARE:.0%}). -->",
           "<routes>"]
    for row in body:
        xml.append(row)
        found = re.match(r'\s*<vehicle id="([^"]+)"', row)
        if found:
            xml += riders[found.group(1)]
    xml.append("</routes>")
    LOADED.write_text("\n".join(xml) + "\n", encoding="utf-8")
    return sum(len(r) for r in riders.values()), through


# ------------------------------------------------------------------------------ other traffic (python run.py --traffic)
def road_ends(net, routes):
    """The road ends: where the jeepney lines come in and go out. Returns ({in edge: name}, {out edge: name})."""
    ins = list(dict.fromkeys(edges[0] for edges in routes.values()))
    outs = list(dict.fromkeys(edges[-1] for edges in routes.values()))
    where = {e: net.getEdge(e).getFromNode().getCoord() for e in ins}
    where.update({e: net.getEdge(e).getToNode().getCoord() for e in outs})
    street = {e: net.getEdge(e).getName() for e in ins + outs}

    def name(e):
        same = [o for o in ins if street[o] == street[e]]
        short = SHORT.get(street[e], street[e].replace(" ", "-") or e)
        if len(same) < 2:
            return short
        xs, ys = [where[o][0] for o in same], [where[o][1] for o in same]
        if max(ys) - min(ys) >= max(xs) - min(xs):
            return short + ("-north" if where[e][1] >= sum(ys) / len(ys) else "-south")
        return short + ("-east" if where[e][0] >= sum(xs) / len(xs) else "-west")

    in_names = {e: name(e) for e in ins}
    out_names = {}
    for e in outs:                                               # an exit is named after the entry beside it
        nearest = min(ins, key=lambda i: math.dist(where[i], where[e]))
        out_names[e] = in_names[nearest]
    return in_names, out_names


def write_traffic(net, routes, per_hour):
    ins, outs = road_ends(net, routes)
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           f"<!-- Generated by tools/make_demand.py: a little other traffic, loaded only with python run.py --traffic.",
           f"     {per_hour:g} cars and motorcycles an hour come in at each road end, {MOTORCYCLE_SHARE:.0%} of them",
           "     motorcycles, at random times (exponential gaps), each going out at another road end. -->",
           "<routes>"]
    xml += ["    " + v for v in VTYPES]
    flows = 0
    for a, a_name in ins.items():
        exits = [b for b, b_name in outs.items() if b_name != a_name
                 and all(net.getShortestPath(net.getEdge(a), net.getEdge(b), vClass=vc)[0]
                         for vc in ("passenger", "motorcycle"))]
        for b in exits:
            for vtype, share in (("motorcycle", MOTORCYCLE_SHARE), ("car", 1 - MOTORCYCLE_SHARE)):
                rate = per_hour * share / len(exits) / 3600     # vehicles a second
                xml.append(f'    <flow id="{vtype}_{a_name}_to_{outs[b]}" type="{vtype}" from="{a}" to="{b}" '
                           f'begin="0" end="{END_S}" period="exp({rate:.6f})" departLane="best" departSpeed="max"/>')
                flows += 1
    xml.append("</routes>")
    TRAFFIC.write_text("\n".join(xml) + "\n", encoding="utf-8")
    return ins, flows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--passengers", type=float, default=PASSENGERS_PER_HOUR,
                    help=f"new passengers on the street an hour, all day (default {PASSENGERS_PER_HOUR})")
    ap.add_argument("--vehicles", type=float, default=VEHICLES_PER_HOUR,
                    help=f"traffic.rou.xml: cars and motorcycles an hour coming in at each road end (default {VEHICLES_PER_HOUR})")
    ap.add_argument("--seed", type=int, default=SEED, help=f"for the random passengers (default {SEED})")
    args = ap.parse_args()

    net = sumolib.net.readNet(str(NET))
    text, routes, lines, jeepneys = load_jeepneys()
    rng = random.Random(args.seed)

    passengers = make_passengers(net, routes, lines, rng, args.passengers)
    write_passengers(net, routes, lines, passengers)
    riders, through = write_loaded(net, text, routes, lines, jeepneys, rng)
    ends, flows = write_traffic(net, routes, args.vehicles)

    out = sum(alight is None for *_, alight, _ in passengers)
    print(f"Wrote {PASSENGERS.relative_to(HERE)}: {len(passengers)} passengers on the street, {out} of them going out "
          "of the area")
    for line, rid in lines.items():
        print(f"  {line:12s} {len(spots(net, routes[rid]))} roadside spots")
    print(f"Wrote {LOADED.relative_to(HERE)}: {len(jeepneys)} jeepneys coming in with {riders} riders "
          f"({riders / len(jeepneys):.1f} each), {through} of them riding on out of the area")
    print(f"Wrote {TRAFFIC.relative_to(HERE)}: {flows} flows from {len(ends)} road ends ({', '.join(ends.values())}); "
          "loaded only with run.py --traffic")


if __name__ == "__main__":
    main()
