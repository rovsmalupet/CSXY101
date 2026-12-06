"""Run flag-down and every designated-stop spacing, with the same people and seeds, and collect the
numbers for finding the optimal setup into one CSV.

    python tools/run_all.py                                  # morning peak 7:00-10:00, 100 to 2000 m, seed 42
    python tools/run_all.py --begin 0:00 --end 24:00         # the whole day
    python tools/run_all.py --seeds 42 43 44                 # repeat runs with other drivers
    python tools/run_all.py --spacings 100 300 500           # only these spacings

Each run's output/ is copied to results/<label>/<behaviour>_seed<N>/ (label: "whole_day" or the time
window, e.g. "0700-0900"). A run already there is skipped, so if it stops (or you close it) just run the
same command again and it goes on where it stopped. --jobs N runs N simulations at once (default 4),
each in its own folder under output/runs/. results/<label>/optimal_check.csv is written at the end with
every finished run in that folder (from this or earlier commands): one row each.
"""

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TRAFFIC_KEYS = ["private_cars", "motorcycles", "private_vehicles", "jeepneys"]
COMMUTER_KEYS = ["passenger_walk_to_the_road_m", "passenger_walk_from_the_jeepney_m", "passenger_walk_total_m",
                 "rider_walk_from_the_jeepney_m", "passenger_wait_min", "walked_the_whole_way",
                 "walked_the_whole_way_m"]


def row(summary, seed):
    check = summary.get("optimal_check", {})
    out = {"behaviour": summary.get("behaviour"), "spacing_m": summary.get("spacing_m") or "", "seed": seed}
    for k in TRAFFIC_KEYS:
        for field in ("trips", "travel_time_min", "speed_kmh"):
            out[f"{k}_{field}"] = (check.get(k) or {}).get(field)
    for k in COMMUTER_KEYS:
        out[k] = check.get(k)
    out.update(collisions=summary.get("collisions"), teleports=summary.get("teleports"),
               ended=summary.get("ended"), run_time_s=summary.get("run_time_s"))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--begin", default="7:00", help="start time of day (default 7:00)")
    ap.add_argument("--end", default="10:00", help="stop time of day (default 10:00; 24:00 for the whole day)")
    ap.add_argument("--spacings", type=int, nargs="+", default=list(range(100, 2001, 100)),
                    help="designated-stop spacings in metres (default 100 200 ... 2000)")
    ap.add_argument("--seeds", type=int, nargs="+", default=[42], help="SUMO seeds (default 42)")
    ap.add_argument("--traffic-scale", type=float, default=1.0,
                    help="times the counted traffic, e.g. 1.5 for the stress scenario (default 1); "
                         "results go to a folder of their own, e.g. results/0700-1000_traffic_x1.5/")
    ap.add_argument("--no-flagdown", action="store_true", help="skip the flag-down runs")
    ap.add_argument("--jobs", type=int, default=4, help="simulations at once, one CPU core and about 0.4 GB each "
                                                        "(default 4; 1 = one after another)")
    args = ap.parse_args()

    whole = args.begin in ("0", "0:00") and args.end in ("24:00", "86400")
    label = "whole_day" if whole else f"{args.begin.replace(':', '').zfill(4)}-{args.end.replace(':', '').zfill(4)}"
    if args.traffic_scale != 1:
        label += f"_traffic_x{args.traffic_scale:g}"
    folder = HERE / "results" / label
    folder.mkdir(parents=True, exist_ok=True)
    runs = [(seed, s) for seed in args.seeds for s in ([None] if not args.no_flagdown else []) + args.spacings]
    print(f"{len(runs)} runs, {args.begin} to {args.end}, into results/{label}/", flush=True)

    sys.path.insert(0, str(HERE / "tools"))
    import make_stops                                    # the stops first, so runs at once never make the same ones
    for spacing in args.spacings:
        d = make_stops.stops_dir(spacing)
        if not all((d / f).exists() for f in ("passengers.rou.xml", "jeepneys_loaded.rou.xml", "jeepney_stops.add.xml")):
            make_stops.main(spacing)
    import scale_traffic                                 # the heavier traffic too, once, before the runs
    scale_traffic.make(args.traffic_scale)

    def name_of(seed, spacing):
        return f"{'flagdown' if spacing is None else f'spacing_{spacing:04d}'}_seed{seed}"

    todo = [(seed, s) for seed, s in runs if not (folder / name_of(seed, s) / "summary.json").exists()]
    print(f"{len(runs) - len(todo)} already done, {len(todo)} to run, {max(1, args.jobs)} at once", flush=True)
    started = time.time()

    def one(seed, spacing):
        name = name_of(seed, spacing)
        out = HERE / "output" / "runs" / name
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        cmd = [sys.executable, str(HERE / "run.py"), "--nogui", "--begin", args.begin, "--end", args.end,
               "--output", str(out), "--seed", str(seed),
               "--traffic-scale", str(args.traffic_scale)] + ([] if spacing is None else ["--spacing", str(spacing)])
        with open(out / "run_all.log", "w", encoding="utf-8") as log:
            code = subprocess.run(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT).returncode
        if code == 0:
            dest = folder / name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(out, dest)
            shutil.rmtree(out, ignore_errors=True)
        return name, code

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for job in as_completed([pool.submit(one, seed, s) for seed, s in todo]):
            name, code = job.result()
            print(f"[{time.time() - started:.0f} s] {name}: " + ("done" if code == 0 else
                  f"FAILED (exit code {code}), see output/runs/{name}/run_all.log"), flush=True)

    done = sorted((d for d in folder.iterdir() if (d / "summary.json").exists()),   # every finished run in the
                  key=lambda d: (d.name.split("_seed")[0] != "flagdown", d.name.split("_seed")[0],  # folder, from
                                 int(d.name.split("_seed")[1])))                    # this or earlier commands
    rows = [row(json.loads((d / "summary.json").read_text(encoding="utf-8")), int(d.name.split("_seed")[1]))
            for d in done]
    if rows:
        with open(folder / "optimal_check.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    print(f"\nDone in {time.time() - started:.0f} s. Results: results/{label}/optimal_check.csv")


if __name__ == "__main__":
    main()
