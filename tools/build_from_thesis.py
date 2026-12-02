"""Build this project's SUMO files from the thesis's starosa_bayan network (PASADA-abm).

Keeps only the roads the thesis's jeepney lines drive in barangay Tagapo of Santa Rosa, Laguna:
National Highway 1 and Rizal Boulevard. Each road goes on ROAD_PAST_M past Tagapo's boundary and is
cut there: a road counts as inside when it is within ROAD_PAST_M of Tagapo. That takes in the
junction just north of Tagapo where the Rizal Boulevard lines turn off National Highway 1. Both
directions of a road are kept. At each traffic light on them, each other road cars may use is kept
too, along its own street up to SIDE_ROAD_M from the light, and cut there (side_roads).

The outline of SM City Santa Rosa (LANDMARK), which is in Tagapo, is drawn in sumo-gui with the
barangay; it comes from the thesis's bayan.osm.

The jeepneys are the thesis's: the same vehicle type (make_vtypes.py), the same lines in both
directions (make_routes.py, settings.JEEPNEY_LINES), cut to the part inside the area, entering
already moving, as the thesis's do: one jeepney every minute on the National Highway 1 line and every
5 minutes on the others (settings.LINE_HEADWAY_S, JEEPNEY_HEADWAY_S: the highway's from the videos'
jeepney counts). Lines that drive the same route here take turns, so their jeepneys do not come in
side by side.

The traffic lights within SM_LIGHTS_M of SM City Santa Rosa are fixed-time: the side roads wait
SIDE_RED_S at red, as the group saw there, and the highway HIGHWAY_RED_S or so (fixed_time). The others adjust to traffic, as the thesis's do
(make_signals.py, SIGNAL_MODE "actuated"): each green lasts as long as vehicles keep coming, from
SIGNAL_MIN_GREEN_S up to SIGNAL_MAX_GREEN_S.

The traffic counts are the thesis's videos (data/traffic_counts/, settings.COUNT_SITES; counts.py):
for each video clip, the vehicles an hour crossing the camera's line each way, per type.

Where people live and where they go are the thesis's (settings.POPULATION_GRID, ACTIVITY_LOCATIONS):
Meta's 2020 population grid (people per ~30 m cell) and the OpenStreetMap activity locations, both
only inside Tagapo.

Writes (relative to this project folder):
    network/tagapo.net.xml            the roads
    network/barangays.poly.xml        the outlines of Tagapo and SM City Santa Rosa, for sumo-gui
    network/signals.add.xml           the traffic lights: fixed-time around SM, else vehicle-actuated
    demand/jeepneys.rou.xml           the jeepney type, lines and every jeepney of the day
    data/barangays.geojson            Tagapo's boundary (lon/lat)
    data/traffic_counts.csv           the videos' counts, for tools/make_demand.py
    data/population.csv               the population grid's cells in Tagapo, for tools/make_demand.py
    data/activity_locations.csv       the activity locations in Tagapo, for tools/make_demand.py
    jeepney.sumocfg                   the simulation

Needs SUMO (netconvert on PATH or SUMO_HOME set), shapely and pyproj. The thesis folder must have
bayan.net.xml, bayan.osm, data/traffic_counts/, data/locations_9_barangays.csv and generated/
(python build.py there), and ../population_extraction/output/ beside it. Run from anywhere:

    python tools/build_from_thesis.py --thesis ../PASADA-abm-starosa-bayan/starosa_bayan

Then run tools/make_demand.py: it makes the passengers and the counted traffic (from the network,
jeepneys and counts written here) that run.py loads.
"""

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent.parent
BARANGAYS = {                      # adm4_pcode in the thesis's santa_rosa_barangays.geojson
    "PH0403428023": "Tagapo",
}
COLORS = {"Tagapo": "0.85,0.35,0.35"}
ROAD_PAST_M = 200.0                # roads go on this far past Tagapo: a road this close to it counts as inside
LANDMARK = "SM City Santa Rosa"    # in Tagapo, on National Highway 1: drawn in sumo-gui
LANDMARK_WAY = "90546125"          # its outline: this way of the thesis's bayan.osm (OpenStreetMap)
MIN_PIECE_M = 1.0                  # shorter bits of a cut road are dropped
SIDE_ROAD_M = 200.0                # the side roads at the traffic lights go this far from the light (straight line)
SIDE_LANE_M = 3.0                  # and their car lanes are at least this wide: OpenStreetMap makes one street 1.6 m
                                   # each way, narrower than a car, and SUMO's cars stood there and jammed the junction
HEADWAY_S = 300                    # one jeepney per line every 5 min (thesis: JEEPNEY_HEADWAY_S)
LINE_HEADWAY_S = {"N1": 60}        # but every minute on National Highway 1: the videos saw 38-74 jeepneys an hour
                                   # each way there (thesis: LINE_HEADWAY_S). Rizal Boulevard's videos missed its jeepneys
SIGNAL_MIN_GREEN_S = 5             # actuated traffic lights: a green lasts at least this (thesis: SIGNAL_MIN_GREEN_S)
SIGNAL_MAX_GREEN_S = 90            # and at most this, while vehicles keep coming (thesis: SIGNAL_MAX_GREEN_S)
SM_LIGHTS_M = 400                  # the traffic lights this close to SM City Santa Rosa's outline (the four at the
                                   # south end of Tagapo) are fixed-time (fixed_time)
SIDE_RED_S = 30                    # the highway's green there, with its yellow: the side roads wait this at red
HIGHWAY_RED_S = 30                 # and the highway's red: the side roads' turns and the crosswalks (the group,
                                   # 2026-12-03: 30 s red and 30 s green)
ALL_RED_S = 1                      # an all-red between turns lasts at most this there
TURN_MIN_S = 3                     # and a turn's green at least this, so the five-road junction's fit in 30 s
JUNCTION_BLOCKER_S = 60            # a vehicle standing inside a junction this long no longer blocks it (thesis)
# the thesis's cameras (settings.COUNT_SITES): where each stood, on which road, which way "away from the
# camera" is (None: the videos' directions are not matched to the road, so half of the two-way count goes
# each way, in the two directions of `ways`), and its videos (folders of the thesis's data/traffic_counts)
COUNT_SITES = {
    "Balibago N1": dict(lonlat=(121.105583, 14.296889), road="National Highway 1", away="N",
                        videos=["traffic_count_Balibago_morning_Nov14", "traffic_count_Balibago_noon",
                                "traffic_count_Balibago_midday_Nov13"]),
    "Tagapo Rizal": dict(lonlat=(121.105585, 14.317625), road="Rizal Boulevard", away=None, ways=("SE", "NW"),
                         videos=["traffic_count_Tagapo_morning", "traffic_count_Tagapo_noon",
                                 "traffic_count_Tagapo_afternoon"]),
}
OPPOSITE = {"N": "S", "S": "N", "E": "W", "W": "E", "NE": "SW", "SW": "NE", "SE": "NW", "NW": "SE"}
SIDE = {"away_from_camera": "away", "toward_camera": "toward",    # the counting pipeline's direction labels
        "right_to_left": "away", "left_to_right": "toward"}
TYPES = ("car", "motorcycle", "bus", "truck")                     # the camera's vehicle types
END_S = 86400                      # a whole day
NET = HERE / "network" / "tagapo.net.xml"
POLY = HERE / "network" / "barangays.poly.xml"
ROUTES = HERE / "demand" / "jeepneys.rou.xml"
GEOJSON = HERE / "data" / "barangays.geojson"
COUNTS = HERE / "data" / "traffic_counts.csv"
POPULATION = HERE / "data" / "population.csv"
LOCATIONS = HERE / "data" / "activity_locations.csv"
SIGNALS = HERE / "network" / "signals.add.xml"
# the thesis's population grid (Meta 2020, settings.POPULATION_GRID) and activity locations (settings.ACTIVITY_LOCATIONS)
POPULATION_GRID = Path("..") / "population_extraction" / "output" / "Santa_Rosa_Population_Density_2020.csv"
ACTIVITY_LOCATIONS = Path("data") / "locations_9_barangays.csv"
CONFIG = HERE / "jeepney.sumocfg"


def netconvert():
    found = shutil.which("netconvert")
    if found:
        return found
    if os.environ.get("SUMO_HOME"):
        return str(Path(os.environ["SUMO_HOME"]) / "bin" / "netconvert")
    raise SystemExit("netconvert not found: install SUMO and set SUMO_HOME")


def twin(edge_id):
    return edge_id[1:] if edge_id.startswith("-") else "-" + edge_id


def side_roads(big, main_edges, lights):
    """{edge: the light's (x, y)}: from each traffic light, each road leaving it that cars may use and
    that is not a jeepney road, followed while it goes on (the same street name, or else the straightest
    way on), until it is SIDE_ROAD_M from the light; with the other direction of each. Not past another
    junction of the jeepney roads, and no branches."""
    out = {}
    main_nodes = {n for e in main_edges if big.hasEdge(e) for n in (big.getEdge(e).getFromNode().getID(),
                                                                     big.getEdge(e).getToNode().getID())}

    def turn(a, b):                                  # how far b turns from a's direction, degrees
        (x0, y0), (x1, y1) = a.getShape()[-2], a.getShape()[-1]
        (x2, y2), (x3, y3) = b.getShape()[0], b.getShape()[1]
        d = math.degrees(math.atan2(x3 - x2, y3 - y2) - math.atan2(x1 - x0, y1 - y0))
        return abs((d + 180) % 360 - 180)

    for light in sorted(lights):
        node = big.getNode(light)
        centre = node.getCoord()
        for e in sorted(node.getOutgoing(), key=lambda x: x.getID()):
            if e.getID() in main_edges or e.getFunction() == "internal" or not e.allows("passenger"):
                continue
            while e.getID() not in out:
                to = e.getToNode()
                if to.getID() in main_nodes:             # it comes back to the jeepney roads: not a side road
                    break
                out[e.getID()] = centre
                if big.hasEdge(twin(e.getID())):
                    out[twin(e.getID())] = centre
                if math.dist(centre, to.getCoord()) >= SIDE_ROAD_M:
                    break
                on = [o for o in to.getOutgoing() if o.allows("passenger") and o.getFunction() != "internal"
                      and o.getToNode() != e.getFromNode() and o.getID() not in main_edges]
                if not on:
                    break
                same = [o for o in on if e.getName() and o.getName() == e.getName()]
                e = min(same or on, key=lambda o: turn(e, o))
    return out


def pieces_of(line, area):
    """The parts of line inside area, in driving order, each as a LineString running the same way."""
    cut = line.intersection(area)
    parts = [p for g in getattr(cut, "geoms", [cut]) if g.geom_type in ("LineString", "MultiLineString")
             for p in getattr(g, "geoms", [g]) if not p.is_empty]
    merged = shapely.line_merge(shapely.MultiLineString(parts)) if parts else None
    out = []
    for p in getattr(merged, "geoms", [merged] if merged is not None and not merged.is_empty else []):
        if p.length < MIN_PIECE_M:
            continue
        if line.project(Point(p.coords[0])) > line.project(Point(p.coords[-1])):
            p = LineString(p.coords[::-1])
        out.append(p)
    return sorted(out, key=lambda p: line.project(Point(p.coords[0])))


def fmt(coords):
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in coords)


def osm_outline(osm, way_id):
    """The outline of an OpenStreetMap way, as [(lon, lat)]. Nodes come before ways in the file."""
    refs = None
    for _, el in ET.iterparse(osm):
        if el.tag == "way" and el.get("id") == way_id:
            refs = [nd.get("ref") for nd in el.iter("nd")]
            break
        if el.tag in ("node", "way"):
            el.clear()
    if not refs:
        raise SystemExit(f"No way {way_id} ({LANDMARK}) in {osm}")
    want, where = set(refs), {}
    for _, el in ET.iterparse(osm):
        if el.tag == "node":
            if el.get("id") in want:
                where[el.get("id")] = (float(el.get("lon")), float(el.get("lat")))
            el.clear()
        elif el.tag == "way":
            break
    return [where[r] for r in refs]


def headway(line):
    """Seconds between a line's jeepneys (line: a route name, e.g. N1_S)."""
    return LINE_HEADWAY_S.get(line.rsplit("_", 1)[0], HEADWAY_S)


def clock_of(filename):
    """A video's clock time, from its file name (VID_<date>_<hhmmss>), in seconds after midnight."""
    hh, mm, ss = re.search(r"_\d{8}_(\d\d)(\d\d)(\d\d)", filename).groups()
    return int(hh) * 3600 + int(mm) * 60 + int(ss)


def write_counts(folder):
    """data/traffic_counts.csv: for each video clip of COUNT_SITES, the vehicles an hour crossing the
    camera's line each way, per type (as the thesis's counts.videos(): one row per clip and direction)."""
    rows = []
    for site, s in COUNT_SITES.items():
        away, toward = (s["away"], OPPOSITE[s["away"]]) if s["away"] else s["ways"]
        lon, lat = s["lonlat"]
        for video in s["videos"]:
            path = folder / video
            joined = path / "recording_segments.csv"
            if joined.is_file():                 # one folder joining several clips: each at its own clock time
                with open(joined, encoding="utf-8", newline="") as f:
                    clips = [(r["video_filename"], float(r["source_duration_seconds"])) for r in csv.DictReader(f)]
            else:
                v = json.loads((path / "metadata" / "run_metadata.json").read_text(encoding="utf-8"))["video"]
                clips = [(v["filename"], float(v["duration_seconds"]))]
            n = {}
            with open(path / "vehicle_events.csv", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    key = (r["video_filename"], SIDE[r["direction"]], r["vehicle_type"])
                    n[key] = n.get(key, 0) + 1
            for k, (name, length) in enumerate(clips):
                def per_hour(side, t):
                    return n.get((name, side, t), 0) * 3600 / length
                for way, side in ((away, "away"), (toward, "toward")):
                    rates = [per_hour(side, t) if s["away"] else (per_hour("away", t) + per_hour("toward", t)) / 2
                             for t in TYPES]
                    rows.append([site, s["road"], lon, lat, "yes" if s["away"] else "no", video, k + 1,
                                 clock_of(name), round(length), way, *(f"{r:.1f}" for r in rates)])
    with open(COUNTS, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["site", "road", "lon", "lat", "directions_matched", "video", "clip", "start_s", "length_s",
                    "direction", *TYPES])
        w.writerows(rows)
    return rows


def write_population(grid, area):
    """data/population.csv: the population grid's cells inside Tagapo with people (Meta 2020: people per
    ~30 m cell, an estimate, not persons), values copied unchanged. Returns (cells, people)."""
    rows, people = [], 0.0
    with open(grid, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if float(r["phl_general_2020"]) > 0 and area.contains(Point(float(r["longitude"]), float(r["latitude"]))):
                rows.append([r["longitude"], r["latitude"], r["phl_general_2020"]])
                people += float(r["phl_general_2020"])
    with open(POPULATION, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["longitude", "latitude", "people"])
        w.writerows(rows)
    return len(rows), people


def write_locations(table, area):
    """data/activity_locations.csv: the thesis's activity locations (OpenStreetMap shops, food,
    schools, workplaces, ...) inside Tagapo. Returns {category: count}."""
    keep = ("location_id", "category", "subtype", "name", "lon", "lat")
    with open(table, encoding="utf-8", newline="") as f:
        rows = [[r[k] for k in keep] for r in csv.DictReader(f) if area.contains(Point(float(r["lon"]), float(r["lat"])))]
    with open(LOCATIONS, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(keep)
        w.writerows(rows)
    categories = {}
    for r in rows:
        categories[r[1]] = categories.get(r[1], 0) + 1
    return categories


def fixed_time(phases, along, cycle=None):
    """A light's phases fixed-time: the phases letting traffic go along the jeepney road (and their
    yellow) last SIDE_RED_S together, so the side roads wait that long at red; the rest (the side
    roads' greens, the turns off the road and the crosswalks, with their yellows and all-reds of at
    most ALL_RED_S) HIGHWAY_RED_S, or longer where their greens need it (at least TURN_MIN_S
    each; 1 s where a green only goes on from the one before, as when its crosswalk turns red), or
    to make the whole cycle last cycle; each green in proportion to netconvert's. Starts with the
    road's green, so the lights around SM City Santa Rosa turn green together. [(duration, state)]."""
    kind = []
    for d, st in phases:
        if any(st[i] in "Gg" for i in along):
            kind.append("go")                        # the jeepney road is green
        elif any(st[i] == "y" for i in along):
            kind.append("amber")                     # its yellow
        elif ("G" in st or "g" in st) and "y" not in st:
            kind.append("other")                     # a green for the side roads, turns or crosswalks
        elif "y" in st:
            kind.append("yellow")                    # their yellows: as they are
        else:
            kind.append("all-red")
    first = next(k for k in range(len(phases)) if kind[k] == "go" and kind[k - 1] != "go")
    order = list(range(first, len(phases))) + list(range(first))

    def greens(st):
        return {i for i, c in enumerate(st) if c in "Gg"}

    def share(ks, total, least):                     # durations of phases ks, each at least least[k], adding up to total
        weights = [phases[k][0] for k in ks]
        rest, out = total - sum(least[k] for k in ks), []
        for n, (k, w) in enumerate(zip(ks, weights)):
            extra = rest - sum(o - least[j] for o, j in zip(out, ks)) if n == len(ks) - 1 else round(rest * w / sum(weights))
            out.append(least[k] + extra)
        return dict(zip(ks, out))

    length = {k: min(phases[k][0], ALL_RED_S) for k in order if kind[k] == "all-red"}
    length.update({k: phases[k][0] for k in order if kind[k] in ("amber", "yellow")})
    amber = sum(length[k] for k in order if kind[k] == "amber")
    between = sum(length[k] for k in order if kind[k] in ("yellow", "all-red"))
    others = [k for k in order if kind[k] == "other"]
    least = {k: 1 if kind[k - 1] == "other" and greens(phases[k][1]) <= greens(phases[k - 1][1])
             else TURN_MIN_S for k in range(len(phases))}
    go = [k for k in order if kind[k] == "go"]
    length.update(share(go, SIDE_RED_S - amber, least))
    red = max(HIGHWAY_RED_S - between, sum(least[k] for k in others))
    if cycle:
        red = max(red, cycle - SIDE_RED_S - between)
    length.update(share(others, red, least))
    return [(length[k], phases[k][1]) for k in order]


def write_signals(net, main, near_sm):
    """network/signals.add.xml: the traffic lights' phases. Those within SM_LIGHTS_M of SM City Santa
    Rosa (near_sm: its outline) fixed-time, the side roads waiting SIDE_RED_S at red (fixed_time); the others
    vehicle-actuated, each green from SIGNAL_MIN_GREEN_S up to SIGNAL_MAX_GREEN_S while vehicles keep
    coming (thesis: make_signals.py). main: the jeepney roads' edges."""
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/build_from_thesis.py: the traffic lights' phases as netconvert made them.",
           f"     Within {SM_LIGHTS_M:g} m of SM City Santa Rosa fixed-time: the side roads wait {SIDE_RED_S} s at red (the",
           f"     highway's green), the highway about {HIGHWAY_RED_S} s (their turns, the crosswalks), all four turning",
           f"     green together. The others vehicle-actuated, each green {SIGNAL_MIN_GREEN_S} to {SIGNAL_MAX_GREEN_S} s"
           " (as the thesis's). -->", "<additional>"]
    def along_of(tls):                               # its links going on along a jeepney road (not a U-turn)
        return {i for i, links in tls.getLinks().items()
                if any(a.getEdge().getID() in main and b.getEdge().getID() in main
                       and b.getEdge().getID() != twin(a.getEdge().getID()) for a, b, _ in links)}

    def near(tls):
        return near_sm.distance(Point(*net.getNode(tls.getID()).getCoord())) <= SM_LIGHTS_M

    cycle = max(sum(d for d, _ in fixed_time([(ph.duration, ph.state) for ph in prog.getPhases()], along_of(tls)))
                for tls in net.getTrafficLights() if near(tls) for prog in tls.getPrograms().values())
    for tls in net.getTrafficLights():
        along = along_of(tls)
        x, y = net.getNode(tls.getID()).getCoord()
        for prog in tls.getPrograms().values():
            phases = [(ph.duration, ph.state) for ph in prog.getPhases()]
            if near_sm.distance(Point(x, y)) <= SM_LIGHTS_M:
                xml.append(f'    <tlLogic id="{tls.getID()}" type="static" programID="fixed" offset="0">')
                xml += [f'        <phase duration="{d:g}" state="{st}"/>' for d, st in fixed_time(phases, along, cycle)]
            else:
                xml.append(f'    <tlLogic id="{tls.getID()}" type="actuated" programID="actuated" offset="0">')
                for d, st in phases:
                    green = ("G" in st or "g" in st) and "y" not in st
                    extra = (f' minDur="{min(SIGNAL_MIN_GREEN_S, d):g}" maxDur="{max(d, SIGNAL_MAX_GREEN_S):g}"'
                             if green else "")
                    xml.append(f'        <phase duration="{d:g}" state="{st}"{extra}/>')
            xml.append("    </tlLogic>")
    xml.append("</additional>")
    SIGNALS.write_text("\n".join(xml) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--thesis", required=True, help="the thesis's starosa_bayan folder")
    args = ap.parse_args()
    thesis = Path(args.thesis).resolve()
    for need in ("bayan.net.xml", "bayan.osm", "generated/jeepney_routes.json", "generated/vtypes.add.xml",
                 "data/santa_rosa_barangays.geojson", POPULATION_GRID, ACTIVITY_LOCATIONS,
                 *(f"data/traffic_counts/{v}/vehicle_events.csv" for s in COUNT_SITES.values() for v in s["videos"])):
        if not (thesis / need).is_file():
            raise SystemExit(f"Missing {thesis / need} (run python build.py in the thesis folder)")

    tmp = Path(tempfile.mkdtemp(prefix="jeepney_abm_"))
    try:
        # 1. the thesis network as plain XML (nodes, edges, connections)
        subprocess.run([netconvert(), "-s", str(thesis / "bayan.net.xml"), "--plain-output-prefix",
                        str(tmp / "bayan")], check=True, capture_output=True)
        nod = ET.parse(tmp / "bayan.nod.xml")
        edg = ET.parse(tmp / "bayan.edg.xml")
        con = ET.parse(tmp / "bayan.con.xml")
        loc = nod.getroot().find("location")
        ox, oy = map(float, loc.get("netOffset").split(","))
        proj = Transformer.from_crs("EPSG:4326", loc.get("projParameter"), always_xy=True)

        def to_xy(geom):                                   # lon/lat -> the network's x/y in metres
            def convert(c):
                x, y = proj.transform(c[:, 0], c[:, 1])
                return np.column_stack([x + ox, y + oy])
            return shapely.transform(geom, convert)

        # 2. the area: Tagapo and ROAD_PAST_M around it
        gj = json.loads((thesis / "data" / "santa_rosa_barangays.geojson").read_text(encoding="utf-8"))
        features = [f for f in gj["features"] if f["properties"].get("adm4_pcode") in BARANGAYS]
        if len(features) != len(BARANGAYS):
            raise SystemExit("Not every barangay of BARANGAYS is in the boundary file")
        GEOJSON.parent.mkdir(exist_ok=True)
        GEOJSON.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False),
                           encoding="utf-8")
        polys = {BARANGAYS[f["properties"]["adm4_pcode"]]: to_xy(shape(f["geometry"])) for f in features}
        area = unary_union(list(polys.values())).buffer(ROAD_PAST_M)

        # 3. the jeepney roads: every edge a thesis line drives, and the other direction of it
        lines = json.loads((thesis / "generated" / "jeepney_routes.json").read_text(encoding="utf-8"))
        nodes = {n.get("id"): n for n in nod.getroot().iter("node")}
        edges = {e.get("id"): e for e in edg.getroot().iter("edge")}
        jeepney_edges = {eid for r in lines.values() for eid in r["edges"]}
        candidates = jeepney_edges | {twin(e) for e in jeepney_edges if twin(e) in edges}

        def geometry(e):
            s = e.get("shape")
            if s:
                return LineString([tuple(map(float, p.split(",")[:2])) for p in s.split()])
            a, b = nodes[e.get("from")], nodes[e.get("to")]
            return LineString([(float(a.get("x")), float(a.get("y"))), (float(b.get("x")), float(b.get("y")))])

        outline = osm_outline(thesis / "bayan.osm", LANDMARK_WAY)
        if not any(to_xy(Polygon(outline)).intersects(p) for p in polys.values()):
            raise SystemExit(f"{LANDMARK} is not in {', '.join(BARANGAYS.values())}")

        # 4. cut them where they leave the area; a cut gets a new node, shared by both directions
        cut_nodes = []                                       # [(id, x, y)]

        def cut_node(x, y):
            for nid, cx, cy in cut_nodes:
                if (cx - x) ** 2 + (cy - y) ** 2 < 1.0:
                    return nid
            nid = f"cut_{len(cut_nodes)}"
            cut_nodes.append((nid, x, y))
            return nid

        pieces = {}                                          # old edge id -> [(new id, from, to, coords|None)]
        for eid in sorted(candidates):
            e = edges[eid]
            line = geometry(e)
            parts = pieces_of(line, area)
            if not parts:
                continue
            if len(parts) == 1 and line.length - parts[0].length < 0.5:
                pieces[eid] = [(eid, e.get("from"), e.get("to"), None)]       # wholly inside: unchanged
                continue
            out = []
            for k, p in enumerate(parts):
                start, end = p.coords[0], p.coords[-1]
                a = e.get("from") if line.project(Point(start)) < 0.5 else cut_node(*start)
                b = e.get("to") if line.length - line.project(Point(end)) < 0.5 else cut_node(*end)
                out.append((eid if len(parts) == 1 else f"{eid}_{k}", a, b, list(p.coords)))
            pieces[eid] = out

        # 4b. the side roads at the traffic lights on them, each cut SIDE_ROAD_M from its light
        import sumolib
        on_map = {p[i] for ps in pieces.values() for p in ps for i in (1, 2)}
        lights = {n for n in on_map if n in nodes and nodes[n].get("type") == "traffic_light"}
        side = side_roads(sumolib.net.readNet(str(thesis / "bayan.net.xml")), candidates, lights)
        for eid in sorted(side):
            e = edges[eid]
            line = geometry(e)
            circle = Point(side[eid]).buffer(SIDE_ROAD_M, quad_segs=64)
            parts = pieces_of(line, circle)
            if not parts:
                continue
            p = min(parts, key=lambda q: q.distance(Point(side[eid])))   # the piece joined to the light
            if line.length - p.length < 0.5:
                pieces[eid] = [(eid, e.get("from"), e.get("to"), None)]
                continue
            start, end = p.coords[0], p.coords[-1]
            a = e.get("from") if line.project(Point(start)) < 0.5 else cut_node(*start)
            b = e.get("to") if line.length - line.project(Point(end)) < 0.5 else cut_node(*end)
            pieces[eid] = [(eid, a, b, list(p.coords))]
        kept = {new: old for old, ps in pieces.items() for new, *_ in ps}
        split = {old for old, ps in pieces.items() if len(ps) > 1}

        # 5. plain XML of the cut network
        n_root = ET.Element("nodes")
        n_root.append(loc)
        used = {p[i] for ps in pieces.values() for p in ps for i in (1, 2)}
        for nid in sorted(used):
            if nid in nodes:
                n_root.append(nodes[nid])
        for nid, x, y in cut_nodes:
            ET.SubElement(n_root, "node", id=nid, x=f"{x:.2f}", y=f"{y:.2f}", type="priority", fringe="outer")
        ET.ElementTree(n_root).write(tmp / "cut.nod.xml", encoding="UTF-8", xml_declaration=True)

        e_root = ET.Element("edges")
        for old, ps in pieces.items():
            for new, a, b, coords in ps:
                e = ET.fromstring(ET.tostring(edges[old]))
                e.set("id", new)
                e.set("from", a)
                e.set("to", b)
                if coords is not None:                     # cut: new shape, length from it
                    e.set("shape", fmt(coords))
                    e.attrib.pop("length", None)
                for lane in e.iter("lane"):
                    width = lane.get("width") or e.get("width")
                    if old in side and lane.get("allow") != "pedestrian" and width and float(width) < SIDE_LANE_M:
                        lane.set("width", f"{SIDE_LANE_M:.2f}")
                    for neigh in list(lane.findall("neigh")):
                        other = neigh.get("lane").rsplit("_", 1)[0]
                        if other not in kept or other in split or old in split:
                            lane.remove(neigh)
                e_root.append(e)
        for rb in edg.getroot().iter("roundabout"):
            if set(rb.get("edges").split()) <= set(kept) - split:
                e_root.append(rb)
        ET.ElementTree(e_root).write(tmp / "cut.edg.xml", encoding="UTF-8", xml_declaration=True)

        # the thesis's turning lanes where both roads are kept and meet at the same junction
        c_root = ET.Element("connections")
        for c in con.getroot().iter("connection"):
            f, t = c.get("from"), c.get("to")
            if f not in pieces or t not in pieces:
                continue
            last, first = pieces[f][-1], pieces[t][0]
            if last[2] == edges[f].get("to") and first[1] == edges[t].get("from") and last[2] == first[1]:
                c.set("from", last[0])
                c.set("to", first[0])
                c_root.append(c)
        ET.ElementTree(c_root).write(tmp / "cut.con.xml", encoding="UTF-8", xml_declaration=True)

        NET.parent.mkdir(exist_ok=True)
        subprocess.run([netconvert(), "--node-files", str(tmp / "cut.nod.xml"), "--edge-files", str(tmp / "cut.edg.xml"),
                        "--connection-files", str(tmp / "cut.con.xml"), "--type-files", str(tmp / "bayan.typ.xml"),
                        "--output-file", str(NET), "--output.street-names", "--crossings.guess",
                        "--offset.disable-normalization",          # the thesis network's x/y, so both line up
                        "--no-warnings"], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 6. the jeepney lines on the cut network: each line's edges that are kept, in order, split where
    # consecutive edges do not join (a line that leaves the area and comes back)
    import sumolib
    net = sumolib.net.readNet(str(NET))

    def joined(a, b):
        return any(c.getFromLane().allows("bus") and c.getToLane().allows("bus")
                   for c in net.getEdge(a).getOutgoing().get(net.getEdge(b), []))

    routes = {}
    for name, r in lines.items():
        seq = [new for old in r["edges"] if old in pieces for new, *_ in pieces[old]]
        runs = []
        for eid in seq:
            if runs and joined(runs[-1][-1], eid):
                runs[-1].append(eid)
            else:
                runs.append([eid])
        runs = [run for run in runs if sum(net.getEdge(e).getLength() for e in run) >= 100]
        for k, run in enumerate(runs):                     # the roads it drives in the area, in order
            road = " + ".join(dict.fromkeys(net.getEdge(e).getName() for e in run if net.getEdge(e).getName()))
            routes[name if len(runs) == 1 else f"{name}_{k + 1}"] = (road, run)

    vtype = next(v for v in ET.parse(thesis / "generated" / "vtypes.add.xml").getroot().iter("vType")
                 if v.get("id") == "jeepney")
    ROUTES.parent.mkdir(exist_ok=True)
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           "<!-- Generated by tools/build_from_thesis.py: the thesis's jeepney type and lines, cut to Tagapo and",
           f"     {ROAD_PAST_M:.0f} m around it. One jeepney per line every {LINE_HEADWAY_S['N1']} s on National Highway 1"
           f" (N1), every {HEADWAY_S} s",
           "     on the others, entering at full speed; lines with the same route here take turns. Each jeepney is its",
           "     own vehicle, named as a flow would name it, so passengers can be aboard it when it comes in",
           "     (tools/make_demand.py). -->",
           "<routes>",
           "    " + ET.tostring(vtype, encoding="unicode").strip()]
    for name, (road, run) in routes.items():
        km = sum(net.getEdge(e).getLength() for e in run) / 1000
        xml.append(f'    <!-- {name}: {road}, {km:.2f} km -->')
        xml.append(f'    <route id="r_{name}" edges="{" ".join(run)}"/>')
    # lines with the same route here (RIZ-FRS and RIZ-N1 part outside the area) take turns: evenly spaced
    same = {}
    for name, (_, run) in routes.items():
        same.setdefault(tuple(run), []).append(name)
    offset = {name: k * headway(name) / len(names) for names in same.values() for k, name in enumerate(names)}
    departures = sorted((k * headway(name) + offset[name], name, k) for name in routes
                        for k in range(math.ceil((END_S - offset[name]) / headway(name))))
    xml += [f'    <vehicle id="{name}.{k}" type="jeepney" route="r_{name}" line="{name}" depart="{t:g}" '
            'departLane="best" departSpeed="max"/>' for t, name, k in departures]
    xml.append("</routes>")
    ROUTES.write_text("\n".join(xml) + "\n", encoding="utf-8")

    # 7. the barangay outlines for sumo-gui, and the simulation
    poly = ['<?xml version="1.0" encoding="UTF-8"?>', "<!-- Generated by tools/build_from_thesis.py -->", "<additional>"]
    for f in features:
        name = BARANGAYS[f["properties"]["adm4_pcode"]]
        g = shape(f["geometry"])
        for k, p in enumerate(getattr(g, "geoms", [g])):
            ring = " ".join(f"{x:.6f},{y:.6f}" for x, y in p.exterior.coords)
            poly.append(f'    <poly id="{name}{"_" + str(k) if k else ""}" type="barangay {name}" color="{COLORS[name]}" '
                        f'fill="0" lineWidth="3" layer="-1" geo="1" shape="{ring}"/>')
    ring = " ".join(f"{x:.6f},{y:.6f}" for x, y in outline)
    poly.append(f'    <poly id="{LANDMARK.replace(" ", "_")}" type="{LANDMARK}" color="0.25,0.45,0.95,0.55" fill="1" '
                f'layer="-2" geo="1" shape="{ring}"/>')
    poly.append("</additional>")
    POLY.write_text("\n".join(poly) + "\n", encoding="utf-8")

    CONFIG.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- Generated by tools/build_from_thesis.py. sumo-gui -c jeepney.sumocfg -->
<configuration>
    <input>
        <net-file value="network/tagapo.net.xml"/>
        <!-- only the jeepneys: python run.py adds the passengers and makes the jeepneys stop for them -->
        <route-files value="demand/jeepneys.rou.xml"/>
        <additional-files value="network/barangays.poly.xml,network/signals.add.xml"/>
    </input>
    <time>
        <begin value="0"/>
        <end value="{END_S}"/>
        <step-length value="1"/>
    </time>
    <processing>
        <!-- as in the thesis: sublanes, so motorcycles can filter past jeepneys -->
        <lateral-resolution value="0.4"/>
        <time-to-teleport value="-1"/>
        <ignore-junction-blocker value="{JUNCTION_BLOCKER_S}"/>
        <collision.action value="warn"/>
        <collision.check-junctions value="true"/>
    </processing>
    <random_number>
        <seed value="42"/>
    </random_number>
</configuration>
""", encoding="utf-8")

    write_signals(sumolib.net.readNet(str(NET), withPrograms=True),
                  {new for old, ps in pieces.items() if old not in side for new, *_ in ps}, to_xy(Polygon(outline)))
    counts = write_counts(thesis / "data" / "traffic_counts")
    tagapo = unary_union([shape(f["geometry"]) for f in json.loads(GEOJSON.read_text(encoding="utf-8"))["features"]])
    cells, people = write_population(thesis / POPULATION_GRID, tagapo)
    categories = write_locations(thesis / ACTIVITY_LOCATIONS, tagapo)

    # 8. what was kept
    per = {}
    for e in net.getEdges():                               # each direction counts half: km of road
        share = 0.5 if net.hasEdge(twin(e.getID())) else 1.0
        per[e.getName() or "(no name)"] = per.get(e.getName() or "(no name)", 0) + share * e.getLength()
    tls = [n for n in net.getNodes() if n.getType() == "traffic_light"]
    print(f"\nWrote {NET.relative_to(HERE)}: {len(kept)} edges, {len(cut_nodes)} cut points, "
          f"{len(tls)} traffic lights")
    print("  " + ", ".join(f"{n} {m / 1000:.2f} km" for n, m in sorted(per.items(), key=lambda x: -x[1])))
    print(f"  roads kept to {ROAD_PAST_M:.0f} m past {', '.join(BARANGAYS.values())}; {LANDMARK} drawn")
    fixed = SIGNALS.read_text(encoding="utf-8").count('type="static"')
    print(f"Wrote {SIGNALS.relative_to(HERE)}: {len(tls)} traffic lights, {fixed} fixed-time around SM City Santa Rosa "
          f"(side roads {SIDE_RED_S} s at red), {len(tls) - fixed} vehicle-actuated")
    print(f"Wrote {COUNTS.relative_to(HERE)}: {len(counts)} rows ({len({(r[5], r[6]) for r in counts})} video clips)")
    print(f"Wrote {POPULATION.relative_to(HERE)}: {cells} population cells in Tagapo, {people:,.0f} people")
    print(f"Wrote {LOCATIONS.relative_to(HERE)}: {sum(categories.values())} activity locations in Tagapo ("
          + ", ".join(f"{k} {n}" for k, n in sorted(categories.items(), key=lambda x: -x[1])) + ")")
    print(f"Wrote {ROUTES.relative_to(HERE)}: {len(routes)} lines")
    for name, (road, run) in routes.items():
        print(f"  {name:12s} {road}: {sum(net.getEdge(e).getLength() for e in run) / 1000:.2f} km, {len(run)} edges, "
              f"every {headway(name)} s")


if __name__ == "__main__":
    main()
