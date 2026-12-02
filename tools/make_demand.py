"""Make the passengers (people on the street who flag jeepneys down, and riders already aboard) and
the counted traffic.

As in the thesis (PASADA starosa_bayan: convert_demand.py, make_background.py):
  * passengers on the street: POPULATION_SHARE of Tagapo's people (Meta 2020) in a day, at random
    times all day (as many each hour). Each lives in a cell of
    Meta's 2020 population grid in Tagapo (data/population.csv), drawn by its people, and appears by
    the jeepney road nearest it (their door; on the side going their way). They walk along the
    sidewalk to the nearest roadside spot: KERB_MARGIN_M in from either end of a piece of road, as if
    where their street meets the main road. There they flag a jeepney going their way (run.py makes
    it stop). Half go to a random activity location in Tagapo (data/activity_locations.csv, the
    thesis's OpenStreetMap places, each by its nearest jeepney road) at least MIN_RIDE_M further
    along: they get off at the roadside spot nearest it and walk the rest. The other half (OUT_SHARE)
    ride to the end of the area and on out, either way along their road,
  * riders: every jeepney comes in ENTRY_LOAD full (60-100% of its seats, drawn evenly). A rider
    goes to a random activity location by the jeepney's road (off at the roadside spot nearest it,
    then walking), or (THROUGH_SHARE) rides on out of the area,
  * counted traffic: cars, motorcycles, buses and trucks on each road a camera filmed
    (data/traffic_counts.csv, from the thesis's videos), each way at the rates the videos counted per
    type, hour by hour: in a video's hour its rates; between two videos' hours, in between, drawn
    straight; before the first and after the last, that video's x PROFILE[hour] / PROFILE[its hour].
    Each vehicle drives the road end to end along the jeepney lines' route past the camera, coming in
    already moving. The camera counts a jeepney as a car, bus or truck, so the simulation's jeepneys
    passing it are taken off its buses and trucks. National Highway 1 has the Balibago camera's counts
    (it stood 2 km south of the map); Rizal Boulevard the Tagapo camera's, only on Rizal Boulevard,
  * side-road traffic: cars and motorcycles coming in from and going out to the side roads at National
    Highway 1's traffic lights (SIDE_PER_HOUR by road type x PROFILE, stand-ins: not counted), to and
    from the highway's ends and the other side roads (side_trips). What of it passes a camera is taken
    off that camera's counted traffic, so the cameras still count what the videos did.

Each passenger and rider has param destination (a location_id and category, or "out"); each
passenger also param home (the population cell, lon,lat), so another model can use the same people.

Run it after tools/build_from_thesis.py, which writes the roads, jeepneys, counts, population cells
and activity locations it reads:

    python tools/make_demand.py

Writes (relative to this project folder):
    demand/passengers.rou.xml        the passengers on the street
    demand/jeepneys_loaded.rou.xml   the jeepneys of demand/jeepneys.rou.xml, each followed by the riders
                                     it comes in with
    demand/traffic.rou.xml           the counted traffic (python run.py --no-traffic leaves it out)

Needs SUMO (SUMO_HOME set, for sumolib). Running it again gives the same files: the randomness has a
fixed seed (--seed).
"""

import argparse
import csv
import math
import os
import random
import re
import sys
from pathlib import Path

if os.environ.get("SUMO_HOME"):
    sys.path.append(str(Path(os.environ["SUMO_HOME"]) / "tools"))
import sumolib  # noqa: E402
from sumolib import geomhelper  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
NET = HERE / "network" / "tagapo.net.xml"
JEEPNEYS = HERE / "demand" / "jeepneys.rou.xml"
LOADED = HERE / "demand" / "jeepneys_loaded.rou.xml"
PASSENGERS = HERE / "demand" / "passengers.rou.xml"
TRAFFIC = HERE / "demand" / "traffic.rou.xml"
COUNTS = HERE / "data" / "traffic_counts.csv"
POPULATION = HERE / "data" / "population.csv"
LOCATIONS = HERE / "data" / "activity_locations.csv"

KERB_MARGIN_M = 10                 # jeepneys stop at least this far from either end of a piece of road (thesis: KERB_MARGIN)
FIRST_M = 60                       # nobody waits in a line's first 60 m: its jeepneys come in at full speed
STOP_S = 15                        # a jeepney stops at least 15 s (thesis: DWELL_S); boarding adds 2 s per passenger (vType)
MIN_RIDE_M = 300                   # nobody rides a jeepney for less than this (thesis: MIN_RIDE, 500 m on its larger map)
POPULATION_SHARE = 0.30            # passengers on the street in a day: 30% of Tagapo's people in Meta's 2020 grid
                                   # (the group, 2026-12-03; 48,283 people: about 14,500 a day, 600 an hour)
OUT_SHARE = 0.5                    # passengers on the street going to the end of the area or out of it
SAME_ROAD_M = 30                   # a home's (or place's) road: the jeepney lines within this of the nearest one
ENTRY_LOAD = (0.6, 1.0)            # riders: each jeepney comes in 60-100% full (of personCapacity), all day
THROUGH_SHARE = 0.5                # riders who ride on out of the area; the rest go to an activity location
PROFILE = [0.10, 0.05, 0.05, 0.05, 0.10, 0.30, 0.70, 1.00, 1.00, 0.93, 0.87, 0.80,   # thesis: BACKGROUND_PROFILE,
           0.83, 0.87, 0.90, 0.93, 0.97, 1.00, 1.00, 0.80, 0.60, 0.40, 0.30, 0.20]   # each hour against the peak
PASSENGER_COLOR = "0,0.8,1"        # light blue in sumo-gui, so they stand out from the yellow jeepneys
END_S = 86400                      # a whole day, as the jeepneys
SEED = 42
MAIN_ROAD = "National Highway 1"   # the side roads at its traffic lights bring traffic onto it and take some off
# side-road traffic at the peak, vehicles an hour coming in from each side road and as many going out, by
# road type: no camera counted them, so stand-ins. Secondary roads: half the thesis's Tagaytay Road gateway
# (settings.GATEWAYS, its OUT); residential streets: a third of that. x PROFILE[hour]. With the whole
# Tagaytay Road figure, the highway jammed for good in the morning (2026-12-03).
SIDE_PER_HOUR = {"highway.secondary": {"car": 150, "motorcycle": 150},
                 "highway.residential": {"car": 50, "motorcycle": 50}}
MAIN_WEIGHT = 1800                 # how often an end of MAIN_ROAD is picked, against a side road's rate (the
                                   # thesis's main-road gateways: 900 cars + 900 motorcycles an hour going out)
TYPES = ("car", "motorcycle", "bus", "truck")                     # the cameras' vehicle types
BEARING = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
# the thesis's types (its generated/vtypes.add.xml, from make_vtypes.py)
VTYPES = [
    '<vType id="car" vClass="passenger" latAlignment="nice" minGapLat="0.4" jmIgnoreJunctionFoeProb="0.01" '
    'color="0.75,0.75,0.75"/>',
    '<vType id="motorcycle" vClass="motorcycle" width="0.75" latAlignment="arbitrary" minGapLat="0.15" '
    'jmIgnoreJunctionFoeProb="0.01" color="0.1,0.9,0.9" guiShape="motorcycle"/>',
    '<vType id="bus" vClass="bus" latAlignment="right" minGapLat="0.4" jmIgnoreJunctionFoeProb="0.01" '
    'color="0.2,0.4,1" guiShape="bus"/>',
    '<vType id="truck" vClass="truck" latAlignment="right" minGapLat="0.4" jmIgnoreJunctionFoeProb="0.01" '
    'color="0.6,0.3,0.1" guiShape="truck"/>',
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
    the last (they leave there), and not in the first FIRST_M. Only where the kerb lane leads on along
    the route: before a turn from another lane (the Rizal Boulevard lines turning off National
    Highway 1), a jeepney that stopped at the kerb stood at the end of its lane for minutes, waiting to
    change lanes, and every jeepney behind it with it. [(edge, from, to, where it starts)]."""
    places, _ = roadside(net, edges)
    first, last = edges[0], edges[-1]
    after = dict(zip(edges, edges[1:]))
    return [(eid, lo, hi, off) for eid, lo, hi, off in places if eid not in (first, last) and hi - lo >= 5
            and any(c.getTo().getID() == after[eid] for c in road_lane(net.getEdge(eid)).getOutgoing())]


def spots(net, edges):
    """The roadside spots of a route (thesis: kerb_spots): both ends of each kerb piece, where people
    coming from a side street reach the main road. [(edge, pos, metres along the route)]."""
    return [(eid, round(pos, 2), off + pos) for eid, lo, hi, off in kerb(net, edges) for pos in (lo, hi)]


def sidewalk_between(edges, a, b):
    """The edges walked along a route's sidewalk from edge a to edge b, forwards or backwards."""
    i, j = edges.index(a), edges.index(b)
    return edges[i:j + 1] if i <= j else edges[j:i + 1][::-1]


# ------------------------------------------------------------------------------ where people live and go
def load_places():
    """The population grid's cells in Tagapo [(lon, lat, people)] and its activity locations [row]."""
    with open(POPULATION, encoding="utf-8", newline="") as f:
        cells = [(float(r["longitude"]), float(r["latitude"]), float(r["people"])) for r in csv.DictReader(f)]
    with open(LOCATIONS, encoding="utf-8", newline="") as f:
        locations = list(csv.DictReader(f))
    return cells, locations


def snap(net, routes, lines, lonlats):
    """For each point (lon, lat), its nearest jeepney road and the point by it where a person appears or
    goes: [({route: (edge, pos, metres along)}, metres to the road)]. Both directions of the road (each
    route within SAME_ROAD_M of the nearest), and only where people can be by the road (roadside)."""
    shapes = {}
    for rid in dict.fromkeys(lines.values()):
        shapes[rid] = []
        for eid, lo, hi, off in roadside(net, routes[rid])[0]:
            lane = road_lane(net.getEdge(eid))
            shape = lane.getShape()
            shapes[rid].append((eid, lo, hi, off, shape, lane.getLength() / geomhelper.polyLength(shape)))
    out = []
    for lon, lat in lonlats:
        xy = net.convertLonLat2XY(lon, lat)
        near = {}
        for rid, places in shapes.items():
            for eid, lo, hi, off, shape, scale in places:
                at, _ = geomhelper.polygonOffsetAndDistanceToPoint(xy, shape)
                pos = min(max(at * scale, lo), hi)
                d = geomhelper.distance(xy, geomhelper.positionAtShapeOffset(shape, pos / scale))
                if rid not in near or d < near[rid][0]:
                    near[rid] = (d, (eid, round(pos, 2), off + round(pos, 2)))
        d0 = min(d for d, _ in near.values())
        out.append(({rid: p for rid, (d, p) in near.items() if d <= d0 + SAME_ROAD_M}, d0))
    return out


# ------------------------------------------------------------------------------ passengers on the street
def make_passengers(net, routes, lines, homes, places, rng, per_hour):
    """[(depart, line, door, board, alight or None, destination or None, home, location or None)].
    homes [(lon, lat, people, {route: point})] and places [(location, {route: point})] as snap() gives
    them. door and destination are (edge, pos, metres along), board and alight roadside spots. alight
    None: going to the end of the area or out of it."""
    line_of = {}
    for line, rid in lines.items():
        line_of.setdefault(rid, line)                    # a route's first line stands for it
    kerbs = {rid: spots(net, routes[rid]) for rid in line_of}
    ahead = {rid: sorted((on[rid][2], k) for k, (_, on) in enumerate(places) if rid in on) for rid in line_of}
    weights = []
    for _, _, people, _ in homes:
        weights.append((weights[-1] if weights else 0) + people)
    out = []
    t = rng.expovariate(per_hour / 3600)
    while t < END_S:
        home = rng.choices(homes, cum_weights=weights)[0]
        on = home[3]
        board = {rid: min(kerbs[rid], key=lambda s: abs(s[2] - door[2])) for rid, door in on.items()}  # shortest walk
        if rng.random() < OUT_SHARE:
            rid = rng.choice(sorted(on))                 # either way along their road
            out.append((t, line_of[rid], on[rid], board[rid], None, None, home, None))
        else:
            reach = {}                                   # location -> the routes from here to there
            for rid in sorted(on):
                if kerbs[rid][-1][2] < board[rid][2] + MIN_RIDE_M:
                    continue
                for along, k in ahead[rid]:
                    if along >= board[rid][2] + MIN_RIDE_M:
                        reach.setdefault(k, []).append(rid)
            if not reach:
                continue                                 # no activity location a ride away: draw another
            k = rng.choice(sorted(reach))
            rid = rng.choice(reach[k])
            dest = places[k][1][rid]
            later = [s for s in kerbs[rid] if s[2] >= board[rid][2] + MIN_RIDE_M]
            alight = min(later, key=lambda s: abs(s[2] - dest[2]))
            out.append((t, line_of[rid], on[rid], board[rid], alight, dest, home, places[k][0]))
        t += rng.expovariate(per_hour / 3600)
    return out


def write_passengers(net, routes, lines, passengers):
    """Each passenger walks to their roadside spot, rides any line that can stop there and then at
    their alighting spot (or goes out where their line does), and walks to where they are going."""
    index = {line: {eid: k for k, eid in enumerate(routes[rid])} for line, rid in lines.items()}
    stops = {line: {(eid, pos) for eid, pos, _ in spots(net, routes[rid])} for line, rid in lines.items()}
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py: random passengers on the street. Each lives in a cell of Meta's",
           "     population grid (drawn by its people; param home: lon,lat) and appears by the nearest jeepney road.",
           "     They walk to the nearest roadside spot and flag a jeepney going their way there (run.py makes it",
           "     stop), or on the way if one comes. They go to a random activity location in Tagapo (param",
           "     destination: its location_id and category): they get off at the roadside spot nearest it and walk",
           f"     the rest. Or ({OUT_SHARE:.0%} of them, destination \"out\") they ride to the end of the area and on out. -->",
           "<routes>"]
    for n, (t, line, door, board, alight, dest, home, location) in enumerate(passengers):
        edges = routes[lines[line]]
        a = board[0]
        b = alight[0] if alight else edges[-1]
        ride = [ln for ln, ix in index.items() if board[:2] in stops[ln] and b in ix and ix[a] < ix[b]
                and (alight[:2] in stops[ln] if alight else routes[lines[ln]][-1] == b)]
        end_pos = alight[1] if alight else road_lane(net.getEdge(b)).getLength()
        where = f'{location["location_id"]} {location["category"]}' if location else "out"
        xml += [f'    <person id="p{n}" depart="{t:.2f}" departPos="{door[1]:.2f}" color="{PASSENGER_COLOR}">',
                f'        <param key="home" value="{home[0]:.6f},{home[1]:.6f}"/>',
                f'        <param key="destination" value="{where}"/>',
                f'        <walk edges="{" ".join(sidewalk_between(edges, door[0], a))}" arrivalPos="{board[1]:.2f}"/>',
                f'        <ride from="{a}" to="{b}" arrivalPos="{end_pos:.2f}" lines="{" ".join(ride)}"/>']
        if alight:
            xml.append(f'        <walk edges="{" ".join(sidewalk_between(edges, b, dest[0]))}" arrivalPos="{dest[1]:.2f}"/>')
        xml.append("    </person>")
    xml.append("</routes>")
    PASSENGERS.write_text("\n".join(xml) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------ riders
def write_loaded(net, text, routes, lines, jeepneys, places, rng):
    """The jeepney file again, each jeepney followed by the riders it comes in with
    (depart="triggered": aboard when it departs; thesis: make_background.write_riders): ENTRY_LOAD of
    its seats, drawn evenly. A rider rides on out of the area (THROUGH_SHARE), or goes to a random
    activity location by the jeepney's road: off at the roadside spot nearest it, then walking."""
    seats = int(re.search(r'personCapacity="(\d+)"', text).group(1))
    fewest, most = math.ceil(ENTRY_LOAD[0] * seats - 1e-9), math.floor(ENTRY_LOAD[1] * seats + 1e-9)
    kerbs = {rid: spots(net, routes[rid]) for rid in dict.fromkeys(lines.values())}
    by_road = {rid: [(loc, on[rid]) for loc, on in places if rid in on] for rid in kerbs}
    riders, through = {}, 0
    for veh, line, depart in jeepneys:
        rid = lines[line]
        edges = routes[rid]
        mine = []
        for i in range(rng.randint(fewest, most)):
            if rng.random() < THROUGH_SHARE:
                last = edges[-1]
                mine.append(f'    <person id="{veh}_r{i}" depart="triggered"><param key="destination" value="out"/>'
                            f'<ride to="{last}" arrivalPos="{road_lane(net.getEdge(last)).getLength():.2f}" '
                            f'lines="{veh}"/></person>')
                through += 1
            else:
                loc, dest = rng.choice(by_road[rid])
                alight = min(kerbs[rid], key=lambda s: abs(s[2] - dest[2]))
                mine.append(f'    <person id="{veh}_r{i}" depart="triggered"><param key="destination" '
                            f'value="{loc["location_id"]} {loc["category"]}"/><ride to="{alight[0]}" '
                            f'arrivalPos="{alight[1]:.2f}" lines="{veh}"/><walk edges="'
                            f'{" ".join(sidewalk_between(edges, alight[0], dest[0]))}" arrivalPos="{dest[1]:.2f}"/>'
                            '</person>')
        riders[veh] = mine
    body = text[text.index("<routes>") + len("<routes>"):text.index("</routes>")].strip("\n").split("\n")
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py from demand/jeepneys.rou.xml: the same jeepneys, each followed",
           "     by the passengers it comes in with (depart=\"triggered\": aboard when it departs): "
           f"{fewest} to {most} of its {seats}",
           f"     seats ({ENTRY_LOAD[0]:.0%}-{ENTRY_LOAD[1]:.0%}), drawn evenly. A rider rides on out of the area"
           f" ({THROUGH_SHARE:.0%}, destination \"out\"), or goes",
           "     to a random activity location by the jeepney's road (param destination: its location_id and",
           "     category): off at the roadside spot nearest it (run.py makes the jeepney stop), then walking. -->",
           "<routes>"]
    for row in body:
        xml.append(row)
        found = re.match(r'\s*<vehicle id="([^"]+)"', row)
        if found:
            xml += riders[found.group(1)]
    xml.append("</routes>")
    LOADED.write_text("\n".join(xml) + "\n", encoding="utf-8")
    return sum(len(r) for r in riders.values()), through


# ------------------------------------------------------------------------------ the counted traffic
def load_counts():
    """{site: {road, lonlat, sided, videos: [{video, start_s, length_s, types: {direction: {type: per hour}}}]}}
    from data/traffic_counts.csv (one row per video clip and direction). sided False: the videos'
    directions are not matched to the road, so each way has half of what they counted both ways."""
    sites = {}
    with open(COUNTS, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            site = sites.setdefault(r["site"], {"road": r["road"], "lonlat": (float(r["lon"]), float(r["lat"])),
                                                "sided": r["directions_matched"] == "yes", "videos": {}})
            clip = site["videos"].setdefault((r["video"], r["clip"]), {
                "video": r["video"], "start_s": float(r["start_s"]), "length_s": float(r["length_s"]), "types": {}})
            clip["types"][r["direction"]] = {t: float(r[t]) for t in TYPES}
    for site in sites.values():
        site["videos"] = list(site["videos"].values())
    return sites


def heading(edge):
    (x0, y0), (x1, y1) = edge.getShape()[0], edge.getShape()[-1]
    return math.degrees(math.atan2(x1 - x0, y1 - y0)) % 360


def site_edges(net, sites):
    """{site: {direction: edge}}: where each camera counts, each way: the edge of its road nearest the
    camera that runs that way (within 60 degrees). A camera off the map (Balibago's, south of it)
    counts at the nearest point of its road on the map."""
    out = {}
    for name, site in sites.items():
        x, y = net.convertLonLat2XY(*site["lonlat"])
        road = [e for e in net.getEdges() if e.getName() == site["road"] and e.getFunction() != "internal"]
        out[name] = {}
        for way in site["videos"][0]["types"]:
            ok = [e for e in road if abs((heading(e) - BEARING[way] + 180) % 360 - 180) < 60]
            if not ok:
                raise SystemExit(f"{name}: {site['road']} does not run {way} on the map")
            out[name][way] = min(ok, key=lambda e: geomhelper.distancePointToPolygon((x, y), e.getShape()))
    return out


def site_routes(net, routes, lines, sites, edges):
    """{site: {direction: (lines, drives)}}: the jeepney lines that drive past each camera going that
    way, and where its counted traffic drives: each of those lines' stretch on the camera's road, from
    where the line joins the road to where it leaves it, each stretch once (thesis: site_routes)."""
    out = {}
    for name, by_way in edges.items():
        road = sites[name]["road"]
        out[name] = {}
        for way, edge in by_way.items():
            mine = [line for line, rid in lines.items() if edge.getID() in routes[rid]]
            if not mine:
                raise SystemExit(f"{name}: no jeepney line drives {road} {way} past the camera ({edge.getID()})")
            drives = []
            for line in mine:
                route = routes[lines[line]]
                i = j = route.index(edge.getID())
                while i > 0 and net.getEdge(route[i - 1]).getName() == road:
                    i -= 1
                while j < len(route) - 1 and net.getEdge(route[j + 1]).getName() == road:
                    j += 1
                if route[i:j + 1] not in drives:
                    drives.append(route[i:j + 1])
            out[name][way] = (mine, drives)
    return out


def site_rates(videos, way, jeepneys):
    """{type: [vehicles an hour, hour by hour]} going that way past a camera, from its videos: in a
    video's hour its rates (the mean of those in the same hour); between the first video's hour and the
    last's, drawn straight between the nearest two; before and after, the nearest video's x
    PROFILE[hour] / PROFILE[its hour]. Less the simulation's jeepneys an hour, which the camera counts
    as buses and trucks, taken off the buses and trucks in proportion (thesis: site_rates)."""
    at = {}
    for v in videos:
        at.setdefault(int(v["start_s"] // 3600), []).append(v["types"][way])
    known = {h: {t: sum(r[t] for r in rs) / len(rs) for t in TYPES} for h, rs in at.items()}
    first, last = min(known), max(known)
    out = {t: [] for t in TYPES}
    for h in range(math.ceil(END_S / 3600)):
        d = h % 24
        if d in known:
            r = dict(known[d])
        elif first < d < last:
            lo, hi = max(k for k in known if k < d), min(k for k in known if k > d)
            f = (d - lo) / (hi - lo)
            r = {t: known[lo][t] * (1 - f) + known[hi][t] * f for t in TYPES}
        else:
            k = first if d < first else last
            r = {t: known[k][t] * PROFILE[d] / PROFILE[k] for t in TYPES}
        large = r["bus"] + r["truck"]
        if large:
            for t in ("bus", "truck"):
                r[t] *= max(0.0, large - jeepneys) / large
        for t in TYPES:
            out[t].append(r[t])
    return out


def spread(rates, rng):
    """Departure times, rates[h] an hour, evenly spaced (what is left of an hour's last gap carries
    over to the next, so fractions add up; thesis: spread)."""
    times, carry = [], rng.random()
    for h, rate in enumerate(rates):
        if rate <= 0:
            carry = 0.0
            continue
        gap = 3600.0 / rate
        t = carry * gap
        while t < 3600.0:
            times.append(h * 3600 + t)
            t += gap
        carry = (t - 3600.0) / gap
    return times


def side_roads(net, routes):
    """The side roads at the traffic lights, by their cut ends: [(name, road type, edge coming in,
    edge going out)]. A cut end: a node with only one road (both directions) that no jeepney drives."""
    main = {e for r in routes.values() for e in r}
    main |= {e[1:] if e.startswith("-") else "-" + e for e in main}
    out = []
    for n in sorted(net.getNodes(), key=lambda n: n.getID()):
        here = n.getIncoming() + n.getOutgoing()
        if len({e.getID().lstrip("-") for e in here}) != 1 or main & {e.getID() for e in here}:
            continue
        come, go = n.getOutgoing(), n.getIncoming()
        e = (come or go)[0]
        out.append((e.getName() or f"street {e.getID().lstrip('-')}", e.getType(),
                    come[0].getID() if come else None, go[0].getID() if go else None))
    return out


def side_trips(net, routes):
    """The side roads' traffic: [(edges, {type: [vehicles an hour, hour by hour]}, about)]. Each side
    road's vehicles coming in (SIDE_PER_HOUR x PROFILE) go to an end of MAIN_ROAD or another side road,
    picked in proportion to MAIN_WEIGHT and the side roads' rates (as the thesis's gateway traffic);
    those going out that do not come from another side road come from the ends of MAIN_ROAD."""
    main = [r for r in routes.values() if net.getEdge(r[0]).getName() == MAIN_ROAD == net.getEdge(r[-1]).getName()]
    ends = sorted({(r[0], s[-1]) for r in main for s in main
                   if net.getEdge(r[0]).getFromNode() == net.getEdge(s[-1]).getToNode()})
    gates = [(f"{MAIN_ROAD} end", None, a, b) for a, b in ends] + side_roads(net, routes)
    rate = {k: SIDE_PER_HOUR.get(g[1], SIDE_PER_HOUR["highway.residential"]) if g[1] else None
            for k, g in enumerate(gates)}
    weight = {k: MAIN_WEIGHT if r is None else sum(r.values()) for k, r in rate.items()}
    peak = {}                                            # (from, to) -> {type: vehicles an hour at the peak}
    for k, r in rate.items():
        if r is None or gates[k][2] is None:
            continue
        to = [j for j in rate if j != k and gates[j][3] is not None]
        total = sum(weight[j] for j in to)
        for j in to:
            for t, n in r.items():
                peak.setdefault((k, j), {}).setdefault(t, 0.0)
                peak[(k, j)][t] += n * weight[j] / total
    mains = [j for j in rate if rate[j] is None and gates[j][2] is not None]
    for k, r in rate.items():
        if r is None or gates[k][3] is None:
            continue
        for t, n in r.items():
            rest = max(0.0, n - sum(p.get(t, 0.0) for (a, b), p in peak.items() if b == k))
            for j in mains:
                peak.setdefault((j, k), {}).setdefault(t, 0.0)
                peak[(j, k)][t] += rest / len(mains)
    out = []
    for (a, b), p in sorted(peak.items()):
        path = net.getShortestPath(net.getEdge(gates[a][2]), net.getEdge(gates[b][3]), vClass="passenger")[0]
        if path is None:
            print(f"  no way from {gates[a][0]} to {gates[b][0]}: left out")
            continue
        hours = range(math.ceil(END_S / 3600))
        out.append(([e.getID() for e in path], {t: [n * PROFILE[h % 24] for h in hours] for t, n in p.items()},
                    f"{gates[a][0]} to {gates[b][0]}"))
    return out


def write_traffic(net, routes, lines, jeepneys, rng):
    """demand/traffic.rou.xml: each camera's road at the rates its videos counted, each way and type,
    shared equally among the stretches its traffic drives, each vehicle driving its stretch end to end,
    coming in already moving (thesis: make_background.counted). And the side roads' traffic
    (side_trips), less the part of it that passes a camera from that camera's road's counted traffic,
    so the cameras still count what the videos did."""
    sites = load_counts()
    edges = site_edges(net, sites)
    side = side_trips(net, routes)
    per_hour = {line: n * 3600 / END_S for line, n in
                ((ln, sum(1 for _, x, _ in jeepneys if x == ln)) for ln in lines)}
    trips, used, about = [], {}, []
    for name, by_way in site_routes(net, routes, lines, sites, edges).items():
        for way, (mine, drives) in by_way.items():
            seen = sum(per_hour[line] for line in mine)             # our jeepneys an hour past the camera
            camera = edges[name][way].getID()
            keys = [f"counted_{name.replace(' ', '_')}_{way}_{k}" for k in range(len(drives))]
            used.update(zip(keys, drives))
            for vtype, rates in site_rates(sites[name]["videos"], way, seen).items():
                rates = [max(0.0, r - sum(s[vtype][h] for e, s, _ in side if camera in e and vtype in s))
                         for h, r in enumerate(rates)]
                for key in keys:
                    trips += [(t, vtype, key) for t in spread([r / len(drives) for r in rates], rng)]
            km = ", ".join(f"{sum(net.getEdge(e).getLength() for e in d) / 1000:.2f} km" for d in drives)
            about.append(f"{name} {way}: counted on {camera}, driving {km} with {', '.join(mine)}")
    for k, (path, rates, what) in enumerate(side):
        used[f"side_{k}"] = path
        for vtype, rs in rates.items():
            trips += [(t, vtype, f"side_{k}") for t in spread(rs, rng)]
    about.append(f"side roads at the traffic lights: {len(side_roads(net, routes))}, "
                 f"{sum(1 for _, _, key in trips if key.startswith('side_'))} vehicles a day")
    trips.sort()
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/make_demand.py from data/traffic_counts.csv: each counted road at the rates",
           "     its camera's videos counted, each way and type, hour by hour (in between the videos' hours drawn",
           "     straight, before and after them following the day's profile), driving the road end to end. And",
           "     the side roads at the traffic lights of National Highway 1 (routes side_*): stand-in rates by road",
           "     type, onto and off the highway and across it; what of it passes a camera is taken off that",
           "     camera's counted traffic. -->",
           "<routes>"]
    xml += ["    " + v for v in VTYPES]
    xml += [f'    <route id="{key}" edges="{" ".join(e)}"/>' for key, e in used.items()]
    xml += [f'    <vehicle id="{vtype}_{i}" type="{vtype}" route="{key}" depart="{t:.2f}" '
            'departLane="best" departSpeed="max"/>' for i, (t, vtype, key) in enumerate(trips)]
    xml.append("</routes>")
    TRAFFIC.write_text("\n".join(xml) + "\n", encoding="utf-8")
    return trips, about


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--share", type=float, default=POPULATION_SHARE,
                    help=f"passengers on the street in a day, as a share of Tagapo's people (default {POPULATION_SHARE})")
    ap.add_argument("--seed", type=int, default=SEED, help=f"for the random passengers (default {SEED})")
    args = ap.parse_args()

    net = sumolib.net.readNet(str(NET))
    text, routes, lines, jeepneys = load_jeepneys()
    same = {}                                            # lines driving the same roads here share one route
    road = {line: same.setdefault(tuple(routes[rid]), rid) for line, rid in lines.items()}
    cells, locations = load_places()
    snapped = snap(net, routes, road, [(lon, lat) for lon, lat, _ in cells])
    homes = [(lon, lat, people, on) for (lon, lat, people), (on, _) in zip(cells, snapped)]
    snapped_places = snap(net, routes, road, [(float(r["lon"]), float(r["lat"])) for r in locations])
    places = [(r, on) for r, (on, _) in zip(locations, snapped_places)]
    rng = random.Random(args.seed)

    per_hour = args.share * sum(p for _, _, p in cells) / 24     # Meta 2020's people in Tagapo x share, over the day
    passengers = make_passengers(net, routes, road, homes, places, rng, per_hour)
    write_passengers(net, routes, road, passengers)
    riders, through = write_loaded(net, text, routes, road, jeepneys, places, rng)
    trips, about = write_traffic(net, routes, lines, jeepneys, random.Random(f"{args.seed}-traffic"))

    people = sum(p for *_, p, _ in homes)
    far = sum(p for (*_, p, _), (_, d) in zip(homes, snapped) if d > 500)
    print(f"Homes: {len(cells)} population cells in Tagapo, {people:,.0f} people; to the nearest jeepney road "
          f"{sum(p * d for (*_, p, _), (_, d) in zip(homes, snapped)) / people:.0f} m on average (by people), "
          f"{far / people:.0%} of them over 500 m")
    print(f"Activity locations: {len(locations)} in Tagapo; to the nearest jeepney road "
          f"{sum(d for _, d in snapped_places) / len(locations):.0f} m on average")
    out = sum(alight is None for *_, alight, _, _, _ in passengers)
    print(f"Wrote {PASSENGERS.relative_to(HERE)}: {len(passengers)} passengers on the street, {out} of them going to the "
          "end of the area or out of it")
    for rid in dict.fromkeys(road.values()):
        names = ", ".join(line for line, r in road.items() if r == rid)
        print(f"  {names:22s} {len(spots(net, routes[rid]))} roadside spots, "
              f"{sum(1 for _, on in places if rid in on)} activity locations by its road, "
              f"{sum(1 for p in passengers if road[p[1]] == rid)} passengers boarding")
    print(f"Wrote {LOADED.relative_to(HERE)}: {len(jeepneys)} jeepneys coming in with {riders} riders "
          f"({riders / len(jeepneys):.1f} each), {through} of them riding on out of the area")
    kinds = {t: sum(1 for _, v, _ in trips if v == t) for t in TYPES}
    busiest = max(range(24), key=lambda h: sum(1 for t, *_ in trips if int(t // 3600) == h))
    print(f"Wrote {TRAFFIC.relative_to(HERE)}: {len(trips)} vehicles in a day ("
          + ", ".join(f"{t} {n}" for t, n in kinds.items()) + f"), the most at {busiest:02d}:00")
    for line in about:
        print("  " + line)


if __name__ == "__main__":
    main()
