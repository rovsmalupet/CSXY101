"""Parameter search: the optimal stop spacing from finished runs, by a walking limit from the literature.

    python tools/parameter_search.py                              # results/0700-1000
    python tools/parameter_search.py results/0700-1000_traffic_x1.5

Reads every run folder (<setup>_seed<N>) that has both summary.json and tripinfo.xml. No new simulations.

1. Full walk per passenger on the street. The simulation only walks them along the main road, so the
   walk from home to the road (straight line from their home cell, the "home" param, to where they
   appear by the road) and from the road to their destination (straight line from where they leave
   the road to the activity location; 0 for those riding out of the area) are added. These two do not
   depend on the setup (same people everywhere) and are worked out once into demand/offroad_walk.json.
2. Jammed runs left out: completed private vehicle trips below Q1 - 1.5 IQR of all runs in the folder
   (Tukey's rule), since a jam keeps stuck vehicles out of the speed averages.
3. Per setup: mean over seeds, with a 95% confidence interval (t distribution).
4. Search: Tolentino & Sigua (2022) measured single walking trips, so each walk is compared on its
   own: a passenger's walk to the jeepney (home -> road -> boarding point) and walk from it (alighting
   point -> road -> destination) are two walks; one who walks the whole way makes one. A spacing is
   acceptable if its walks meet a limit from that study; the optimal spacing is the acceptable one with
   the highest private vehicle speed. Two limits:
     * 75th percentile walk <= 680 m, which Tolentino & Sigua call the acceptable walking distance (main rule);
     * 85th percentile walk <= 872.5 m, their 85th percentile, as a check of how much the answer
       depends on the limit.

Writes <folder>/parameter_search.csv (one row per setup) and prints the tables.
"""

import argparse
import csv
import json
import math
import statistics
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "tools"))
from make_demand import NET, PASSENGERS  # noqa: E402

LOCATIONS = HERE / "data" / "activity_locations.csv"
OFFROAD = HERE / "demand" / "offroad_walk.json"
RRL_P85_M = 872.5
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26, 10: 2.23,
       12: 2.18, 15: 2.13, 20: 2.09, 25: 2.06, 30: 2.04}


def t95(df):
    return T95[max(k for k in T95 if k <= df)] if df >= 1 else float("nan")


def offroad():
    """{passenger id: [home -> road m, road -> destination m]}, cached until the passengers change."""
    if OFFROAD.exists() and OFFROAD.stat().st_mtime >= PASSENGERS.stat().st_mtime:
        return json.loads(OFFROAD.read_text(encoding="utf-8"))
    import sumolib
    from sumolib.geomhelper import positionAtShapeOffset
    print("Working out the walks off the main road (once)...", flush=True)
    net = sumolib.net.readNet(str(NET))
    loc = {r["location_id"]: (float(r["lon"]), float(r["lat"])) for r in csv.DictReader(open(LOCATIONS, encoding="utf-8"))}

    def point(edge, pos):
        return positionAtShapeOffset(net.getEdge(edge).getLanes()[0].getShape(), pos)
    out = {}
    for p in ET.parse(PASSENGERS).getroot().iter("person"):
        par = {q.get("key"): q.get("value") for q in p.iter("param")}
        hx, hy = net.convertLonLat2XY(*map(float, par["home"].split(",")))
        x, y = point(p.find("walk").get("edges").split()[0], float(p.get("departPos")))
        dest = 0.0
        if par["destination"] != "out":
            lx, ly = net.convertLonLat2XY(*loc[par["destination"].split()[0]])
            w = p.findall("walk")[-1]
            x2, y2 = point(w.get("edges").split()[-1], float(w.get("arrivalPos")))
            dest = math.hypot(lx - x2, ly - y2)
        out[p.get("id")] = [round(math.hypot(hx - x, hy - y), 1), round(dest, 1)]
    OFFROAD.write_text(json.dumps(out), encoding="utf-8")
    return out


def one_run(folder, off):
    """A run's numbers: from summary.json (speeds) and tripinfo.xml (each passenger's full walk)."""
    s = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    walks, legs, whole = [], [], 0

    def walked(stages):
        return sum(min(float(st.get("routeLength")), float(st.get("duration")) * float(st.get("maxSpeed")))
                   for st in stages if st.tag == "walk")
    for _, el in ET.iterparse(folder / "tripinfo.xml"):
        if el.tag == "personinfo" and el.get("id") in off:          # passengers on the street (not riders)
            stages = list(el)
            home, dest = off[el.get("id")]
            k = next((i for i, st in enumerate(stages) if st.tag == "ride"), None)
            if k is None:                                            # walked the whole way: one walk
                whole += 1
                legs.append(home + walked(stages) + dest)
            else:
                legs.append(home + walked(stages[:k]))               # to the jeepney
                if k + 1 < len(stages):
                    legs.append(walked(stages[k + 1:]) + dest)       # from the jeepney
            walks.append(home + walked(stages) + dest)
            el.clear()
        elif el.tag == "tripinfo":
            el.clear()
    walks.sort()
    legs.sort()
    check = s.get("optimal_check", {})
    pv, jp = check.get("private_vehicles", {}), check.get("jeepneys", {})
    return {
        "pv_trips": pv.get("trips"), "pv_speed_kmh": pv.get("speed_kmh"), "pv_travel_min": pv.get("travel_time_min"),
        "jeepney_speed_kmh": jp.get("speed_kmh"), "jeepney_travel_min": jp.get("travel_time_min"),
        "wait_min": check.get("passenger_wait_min"),
        "walk_mean_m": statistics.mean(walks) if walks else None,
        "walk_p75_m": legs[int(0.75 * len(legs))] if legs else None,
        "walk_p85_m": legs[int(0.85 * len(legs))] if legs else None,
        "walk_per_walk_mean_m": statistics.mean(legs) if legs else None,
        "share_within_rrl_p85": sum(w <= RRL_P85_M for w in legs) / len(legs) if legs else None,
        "walked_whole_way": whole, "passengers": len(walks),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default="results/0700-1000", help="results folder (default results/0700-1000)")
    args = ap.parse_args()
    folder = (HERE / args.folder).resolve()
    off = offroad()

    runs = []
    for d in sorted(folder.glob("*_seed*")):
        if (d / "summary.json").exists() and (d / "tripinfo.xml").exists():
            setup, seed = d.name.rsplit("_seed", 1)
            print(f"  reading {d.name}", flush=True)
            runs.append(dict(setup=setup, seed=int(seed), **one_run(d, off)))
    if not runs:
        raise SystemExit(f"No runs with summary.json and tripinfo.xml in {folder}")

    trips = sorted(r["pv_trips"] for r in runs)
    q1, _, q3 = statistics.quantiles(trips, n=4)
    cut = q1 - 1.5 * (q3 - q1)
    kept = [r for r in runs if r["pv_trips"] >= cut]
    print(f"\n{len(runs)} runs; jammed (fewer than {cut:.0f} private vehicle trips, Tukey): "
          f"{len(runs) - len(kept)} left out: " + ", ".join(f"{r['setup']} seed {r['seed']}" for r in runs if r not in kept))

    by = defaultdict(list)
    for r in kept:
        by[r["setup"]].append(r)
    order = sorted(by, key=lambda k: -1 if k == "flagdown" else int(k.split("_")[1]))
    keys = ["pv_speed_kmh", "pv_travel_min", "jeepney_speed_kmh", "jeepney_travel_min", "walk_mean_m", "walk_p75_m",
            "walk_p85_m", "walk_per_walk_mean_m",
            "share_within_rrl_p85", "walked_whole_way", "wait_min"]
    table = []
    for k in order:
        rs = by[k]
        row = {"setup": k, "spacing_m": "" if k == "flagdown" else int(k.split("_")[1]), "runs": len(rs),
               "seeds_left_out": sum(1 for r in runs if r["setup"] == k) - len(rs)}
        for key in keys:
            v = [r[key] for r in rs if r[key] is not None]
            row[key] = statistics.mean(v) if v else None
            row[key + "_ci95"] = (t95(len(v) - 1) * statistics.stdev(v) / math.sqrt(len(v))) if len(v) > 1 else None
        table.append(row)

    with open(folder / "parameter_search.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)

    fmt = lambda v, ci, d=2: "-" if v is None else (f"{v:.{d}f}" + (f" ± {ci:.{d}f}" if ci else ""))  # noqa: E731
    print(f"\n{'setup':14s}{'runs':>5s}  {'private veh. speed':>18s}  {'75th pct walk (m)':>18s}  "
          f"{'85th pct walk (m)':>18s}  {'walked whole way':>16s}")
    for r in table:
        print(f"{r['setup']:14s}{r['runs']:5d}  {fmt(r['pv_speed_kmh'], r['pv_speed_kmh_ci95']):>18s}  "
              f"{fmt(r['walk_p75_m'], r['walk_p75_m_ci95'], 0):>18s}  "
              f"{fmt(r['walk_p85_m'], r['walk_p85_m_ci95'], 0):>18s}  {fmt(r['walked_whole_way'], None, 0):>16s}")

    print("\nParameter search: optimal = the acceptable spacing with the highest private vehicle speed")
    for key, limit, label in [("walk_p75_m", 680, "75th percentile walk <= 680 m (main rule)"),
                              ("walk_p85_m", RRL_P85_M, "85th percentile walk <= 872.5 m (check)")]:
        ok = [r for r in table if r["setup"] != "flagdown" and r[key] is not None and r[key] <= limit]
        best = max(ok, key=lambda r: r["pv_speed_kmh"]) if ok else None
        print(f"  {label}: acceptable {', '.join(str(r['spacing_m']) for r in ok) or 'none'} -> optimal: "
              + (f"{best['spacing_m']} m ({best['pv_speed_kmh']:.2f} km/h, {best['runs']} runs)" if best else "none"))
    print(f"\nWrote {(folder / 'parameter_search.csv').relative_to(HERE)}")


if __name__ == "__main__":
    main()
