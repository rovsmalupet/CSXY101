"""Run flag-down and every designated-stop spacing, with the same people and seeds, and collect the
numbers for finding the optimal setup into one CSV.

    python tools/run_all.py                                  # morning peak 7:00-10:00, 100 to 2000 m, seed 42
    python tools/run_all.py --begin 0:00 --end 24:00         # the whole day
    python tools/run_all.py --seeds 42 43 44                 # repeat runs with other drivers
    python tools/run_all.py --spacings 100 300 500           # only these spacings

Each run's output/ is copied to results/<label>/<behaviour>_seed<N>/ (label: "whole_day" or the time
window, e.g. "0700-0900"). A run already there is skipped, so if it stops (or you close it) just run the
same command again and it goes on where it stopped. After each run, results/<label>/optimal_check.csv
is written again with every finished run: one row each.
"""

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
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
    ap.add_argument("--no-flagdown", action="store_true", help="skip the flag-down runs")
    args = ap.parse_args()

    whole = args.begin in ("0", "0:00") and args.end in ("24:00", "86400")
    label = "whole_day" if whole else f"{args.begin.replace(':', '').zfill(4)}-{args.end.replace(':', '').zfill(4)}"
    folder = HERE / "results" / label
    folder.mkdir(parents=True, exist_ok=True)
    runs = [(seed, s) for seed in args.seeds for s in ([None] if not args.no_flagdown else []) + args.spacings]
    print(f"{len(runs)} runs, {args.begin} to {args.end}, into results/{label}/", flush=True)

    rows, started = [], time.time()
    for n, (seed, spacing) in enumerate(runs, 1):
        name = f"{'flagdown' if spacing is None else f'spacing_{spacing:04d}'}_seed{seed}"
        dest = folder / name
        if not (dest / "summary.json").exists():
            print(f"\n=== [{n}/{len(runs)}] {name} ({time.time() - started:.0f} s so far) ===", flush=True)
            cmd = [sys.executable, str(HERE / "run.py"), "--nogui", "--begin", args.begin, "--end", args.end,
                   "--seed", str(seed)] + ([] if spacing is None else ["--spacing", str(spacing)])
            done = subprocess.run(cmd, cwd=HERE)
            if done.returncode != 0:
                print(f"!!! {name} failed (exit code {done.returncode}); going on with the next run", flush=True)
                continue
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(HERE / "output", dest)
        else:
            print(f"[{n}/{len(runs)}] {name}: already done, skipped", flush=True)
        rows.append(row(json.loads((dest / "summary.json").read_text(encoding="utf-8")), seed))
        with open(folder / "optimal_check.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    print(f"\nDone in {time.time() - started:.0f} s. Results: results/{label}/optimal_check.csv")


if __name__ == "__main__":
    main()
