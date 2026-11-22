"""Make the passengers and the other traffic, for both ways jeepneys can pick people up.

The project compares two ways (python run.py stops / flagdown / compare):
    stops      jeepneys stop only at pickup spots, about every SPACING_M. Passengers walk to the spot
               nearest them, ride to the spot nearest where they are going and walk the rest
    flagdown   passengers wait where they are and flag a jeepney down. It stops beside them and drops
               them off where they are going (run.py makes it stop)
Both have the same passengers: the same random times, start points and destinations by the road.

Run it after tools/build_from_thesis.py, which writes the roads and jeepney lines it reads:

    python tools/make_demand.py

Writes (relative to this project folder):
    network/jeepney_stops.add.xml        stops: the pickup spots
    demand/jeepneys_stops.rou.xml        stops: the lines of demand/jeepneys.rou.xml with a stop at every
                                         spot they pass, on demand: only when someone gets on or off there
    demand/passengers_stops.rou.xml      stops: the passengers, walking to and from the spots
    demand/passengers_flagdown.rou.xml   flagdown: the same passengers, waiting where they are
    demand/traffic.rou.xml               both: random cars and motorcycles between the road ends

Needs SUMO (SUMO_HOME set, for sumolib). Running it again gives the same files: the randomness has a
fixed seed (--seed).
"""

import argparse
import math
import os
import random
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

if os.environ.get("SUMO_HOME"):
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
NET = HERE / "network" / "santarosa_3brgy.net.xml"
JEEPNEYS = HERE / "demand" / "jeepneys.rou.xml"
STOPS = HERE / "network" / "jeepney_stops.add.xml"
JEEPNEYS_STOPS = HERE / "demand" / "jeepneys_stops.rou.xml"
PASSENGERS_STOPS = HERE / "demand" / "passengers_stops.rou.xml"
PASSENGERS_FLAGDOWN = HERE / "demand" / "passengers_flagdown.rou.xml"
TRAFFIC = HERE / "demand" / "traffic.rou.xml"

SPACING_M = 200                    # stops: a pickup spot about every 200 m along each line
SPOT_LENGTH_M = 15                 # stops: room for one jeepney (7 m) and its gap
EDGE_MARGIN_M = 5                  # stops: spots this far from the ends of a road piece (crosswalks, junctions)
KERB_MARGIN_M = 10                 # passengers stand this far from the ends of a road piece (thesis: KERB_MARGIN)
FIRST_M = 60                       # no spot and nobody waiting in a line's first 60 m: its jeepneys come in at full speed
STOP_S = 5                         # both: a jeepney stops at least 5 s; boarding adds 2 s per passenger (vType)
MIN_RIDE_M = 300                   # nobody rides a jeepney for less than this
PASSENGERS_PER_HOUR = 240          # one new passenger every 15 s on average, all day
VEHICLES_PER_HOUR = 120            # cars and motorcycles coming in at each road end, all day
MOTORCYCLE_SHARE = 0.7             # the thesis's Balibago count: 40,284 motorcycles to 17,556 cars
END_S = 86400                      # a whole day, as the jeepneys
SEED = 42
SHORT = {"National Highway 1": "N1", "Rizal Boulevard": "RIZ", "Felix Reyes Street": "FRS"}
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
    """The jeepney file as a tree (comments kept), the text before its root, {route: edges}, {line: route}."""
    text = JEEPNEYS.read_text(encoding="utf-8")
    prolog = text[:text.index("<routes")]
    tree = ET.ElementTree(ET.fromstring(text[len(prolog):], ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))))
    routes = {r.get("id"): r.get("edges").split() for r in tree.getroot().iter("route")}
    lines = {f.get("line"): f.get("route") for f in tree.getroot().iter("flow")}
    return tree, prolog, routes, lines


# ------------------------------------------------------------------------------ stops: the pickup spots
def place_spots(net, routes):
    """Spots along every line, about SPACING_M apart. Lines sharing a road share its spots."""
    spots = []                                                   # [{id, edge, lane, start, end, name}]

    for edges in routes.values():
        offs, total = offsets(net, edges)
        index = {eid: k for k, eid in enumerate(edges)}

        def along(spot):
            return offs[index[spot["edge"]]] + spot["end"]

        last = FIRST_M - SPACING_M
        while last + SPACING_M <= total - EDGE_MARGIN_M:
            target = last + SPACING_M
            lo, hi = last + SPACING_M / 2, target + SPACING_M / 2
            near = [along(s) for s in spots if s["edge"] in index and lo < along(s) <= hi]
            if near:                                             # another line already put one here
                last = min(near, key=lambda d: abs(d - target))
                continue
            best = None
            for k, eid in enumerate(edges):                      # the road piece nearest the target with room
                lane = road_lane(net.getEdge(eid))
                length = lane.getLength()
                if length < SPOT_LENGTH_M + 2 * EDGE_MARGIN_M:
                    continue
                end = min(max(target - offs[k] + SPOT_LENGTH_M / 2, SPOT_LENGTH_M + EDGE_MARGIN_M),
                          length - EDGE_MARGIN_M)
                d = offs[k] + end
                taken = any(s["edge"] == eid and abs(s["end"] - end) < SPOT_LENGTH_M for s in spots)
                if lo < d <= hi and d >= FIRST_M and not taken and \
                        (best is None or abs(d - target) < abs(best[0] - target)):
                    best = (d, eid, lane, end)
            if best is None:                                     # no room near here: try further on
                last = target
                continue
            d, eid, lane, end = best
            spots.append({"id": f"spot_{len(spots)}", "edge": eid, "lane": lane.getID(), "start": end - SPOT_LENGTH_M,
                          "end": end, "name": net.getEdge(eid).getName()})
            last = d
    return spots


def stops_of(net, routes, spots):
    """Each route's spots in driving order, as [(metres along the route, spot)]."""
    out = {}
    for rid, edges in routes.items():
        offs, _ = offsets(net, edges)
        index = {eid: k for k, eid in enumerate(edges)}
        on = [(offs[index[s["edge"]]] + s["end"], s) for s in spots if s["edge"] in index]
        out[rid] = sorted([(d, s) for d, s in on if d >= FIRST_M], key=lambda x: x[0])
    return out


def write_spots(spots, served_by):
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py: roadside spots where jeepneys pick up and drop off passengers",
           f"     (run.py stops), about every {SPACING_M} m along each line. -->",
           "<additional>"]
    for s in spots:
        xml.append(f'    <busStop id="{s["id"]}" name="{s["name"]}" lane="{s["lane"]}" startPos="{s["start"]:.2f}" '
                   f'endPos="{s["end"]:.2f}" lines="{" ".join(served_by[s["id"]])}" personCapacity="30"/>')
    xml.append("</additional>")
    STOPS.write_text("\n".join(xml) + "\n", encoding="utf-8")


def write_jeepneys_stops(tree, route_stops):
    """A copy of the jeepney lines with an on-demand stop at every spot they pass."""
    root = tree.getroot()
    for r in root.iter("route"):
        for _, s in route_stops[r.get("id")]:
            ET.SubElement(r, "stop", busStop=s["id"], duration=str(STOP_S), onDemand="true")
    ET.indent(tree, "    ")
    body = ET.tostring(root, encoding="unicode").replace(" />", "/>")
    JEEPNEYS_STOPS.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- Generated by tools/make_demand.py (run.py stops): the jeepney lines of demand/jeepneys.rou.xml, each\n"
        "     stopping at every pickup spot on its way (network/jeepney_stops.add.xml), but only when someone gets\n"
        f"     on or off there (onDemand), for at least {STOP_S} s. -->\n" + body + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------ passengers
def roadside(net, edges):
    """Where along a route passengers can stand, and a jeepney can stop beside them:
    [(edge, from, to, where the edge starts along the route)], and the route's length."""
    offs, total = offsets(net, edges)
    out = []
    for k, eid in enumerate(edges):
        e = net.getEdge(eid)
        length = min(road_lane(e).getLength(), sidewalk(e).getLength())
        lo, hi = max(KERB_MARGIN_M, FIRST_M - offs[k]), length - KERB_MARGIN_M
        if hi - lo >= 1:
            out.append((eid, lo, hi, offs[k]))
    return out, total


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


def make_passengers(net, routes, lines, rng, per_hour):
    """Random passengers: [(depart, line, start (edge, pos, along), destination (edge, pos, along))].
    Each takes a random line, a random start by its road and a destination at least MIN_RIDE_M on."""
    places = {line: roadside(net, routes[rid]) for line, rid in lines.items()}
    out = []
    t = rng.expovariate(per_hour / 3600)
    while t < END_S:
        line = rng.choice(list(lines))
        where, total = places[line]
        start = pick(rng, where, 0, total - MIN_RIDE_M)
        end = start and pick(rng, where, start[2] + MIN_RIDE_M, total)
        if end:
            out.append((t, line, start, end))
            t += rng.expovariate(per_hour / 3600)
    return out


def write_passengers_flagdown(net, routes, lines, passengers):
    """flagdown: each passenger waits where they are; the jeepney drops them off where they are going.
    Their lines: every line passing their start (not in its first FIRST_M) and then their destination."""
    index = {line: {eid: k for k, eid in enumerate(routes[rid])} for line, rid in lines.items()}
    offs = {line: offsets(net, routes[rid])[0] for line, rid in lines.items()}
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py (run.py flagdown): random passengers, each waiting by the road",
           "     where they are for a jeepney going their way, which run.py makes stop for them and drop them off",
           "     where they are going. The same passengers as passengers_stops.rou.xml. -->",
           "<routes>"]
    for n, (t, _, (a, a_pos, _), (b, b_pos, _)) in enumerate(passengers):
        ride = [line for line, ix in index.items() if a in ix and b in ix and ix[a] < ix[b]
                and offs[line][ix[a]] + a_pos >= FIRST_M]
        xml += [f'    <person id="p{n}" depart="{t:.2f}" departPos="{a_pos:.2f}">',
                f'        <ride from="{a}" to="{b}" arrivalPos="{b_pos:.2f}" lines="{" ".join(ride)}"/>',
                "    </person>"]
    xml.append("</routes>")
    PASSENGERS_FLAGDOWN.write_text("\n".join(xml) + "\n", encoding="utf-8")


def sidewalk_between(edges, a, b):
    """The edges walked along a route's sidewalk from edge a to edge b, forwards or backwards."""
    i, j = edges.index(a), edges.index(b)
    return edges[i:j + 1] if i <= j else edges[j:i + 1][::-1]


def write_passengers_stops(routes, lines, route_stops, passengers):
    """stops: each passenger walks along the sidewalk to the spot of their line nearest them, rides to the
    spot nearest their destination (one after it) and walks there. Their lines: every line stopping at both."""
    order = {line: {s["id"]: k for k, (_, s) in enumerate(route_stops[rid])} for line, rid in lines.items()}
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py (run.py stops): random passengers, each walking to the pickup",
           "     spot nearest them, riding any jeepney going their way to the spot nearest where they are going",
           "     and walking the rest. The same passengers as passengers_flagdown.rou.xml. -->",
           "<routes>"]
    for n, (t, line, (a, a_pos, a_along), (b, b_pos, b_along)) in enumerate(passengers):
        rs = route_stops[lines[line]]
        i = min(range(len(rs) - 1), key=lambda k: abs(rs[k][0] - a_along))
        j = min(range(i + 1, len(rs)), key=lambda k: abs(rs[k][0] - b_along))
        board, alight = rs[i][1], rs[j][1]
        ride = [ln for ln, o in order.items() if board["id"] in o and alight["id"] in o and o[board["id"]] < o[alight["id"]]]
        edges = routes[lines[line]]
        xml += [f'    <person id="p{n}" depart="{t:.2f}" departPos="{a_pos:.2f}">',
                f'        <walk edges="{" ".join(sidewalk_between(edges, a, board["edge"]))}" busStop="{board["id"]}"/>',
                f'        <ride busStop="{alight["id"]}" lines="{" ".join(ride)}"/>',
                f'        <walk edges="{" ".join(sidewalk_between(edges, alight["edge"], b))}" '
                f'arrivalPos="{b_pos:.2f}"/>',
                "    </person>"]
    xml.append("</routes>")
    PASSENGERS_STOPS.write_text("\n".join(xml) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------ other traffic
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
           f"<!-- Generated by tools/make_demand.py: a little other traffic. {per_hour:g} cars and motorcycles an hour",
           f"     come in at each road end, {MOTORCYCLE_SHARE:.0%} of them motorcycles, at random times (exponential",
           "     gaps), each going out at another road end. -->",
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
                    help=f"new passengers an hour, all day (default {PASSENGERS_PER_HOUR})")
    ap.add_argument("--vehicles", type=float, default=VEHICLES_PER_HOUR,
                    help=f"cars and motorcycles an hour coming in at each road end (default {VEHICLES_PER_HOUR})")
    ap.add_argument("--seed", type=int, default=SEED, help=f"for the random passengers (default {SEED})")
    args = ap.parse_args()

    net = sumolib.net.readNet(str(NET))
    tree, _, routes, lines = load_jeepneys()

    spots = place_spots(net, routes)
    route_stops = stops_of(net, routes, spots)
    served_by = {s["id"]: [line for line, rid in lines.items() if any(t is s for _, t in route_stops[rid])]
                 for s in spots}
    write_spots(spots, served_by)
    write_jeepneys_stops(tree, route_stops)

    passengers = make_passengers(net, routes, lines, random.Random(args.seed), args.passengers)
    write_passengers_flagdown(net, routes, lines, passengers)
    write_passengers_stops(routes, lines, route_stops, passengers)
    ends, flows = write_traffic(net, routes, args.vehicles)

    print(f"Wrote {STOPS.relative_to(HERE)}: {len(spots)} pickup spots")
    for line, rid in lines.items():
        print(f"  {line:12s} stops at {len(route_stops[rid])} spots")
    print(f"Wrote {JEEPNEYS_STOPS.relative_to(HERE)}: the jeepney lines with on-demand stops at the spots")
    print(f"Wrote {PASSENGERS_STOPS.relative_to(HERE)} and {PASSENGERS_FLAGDOWN.relative_to(HERE)}: "
          f"{len(passengers)} passengers")
    print(f"Wrote {TRAFFIC.relative_to(HERE)}: {flows} flows from {len(ends)} road ends ({', '.join(ends.values())})")


if __name__ == "__main__":
    main()
