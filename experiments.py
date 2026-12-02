import argparse
import csv
import json
import math
import os
import statistics
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from xml.etree import ElementTree as ET

from run import run
from tools.make_demand import generate

ROOT = Path(__file__).resolve().parent
CONDITIONS = {"normal": (1, 1, 1, 1), "rain": (1, 1, .70, 1.5), "peak": (1.5, 2, 1, 1)}
METRICS = ("completion_pct", "door_min", "wait_min", "walk_min", "actual_walk_m", "planned_walk_m", "jeepney_trip_min", "stops_per_trip", "other_loss_s", "other_completion_pct", "collisions", "teleports")


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as stream:
        w = csv.DictWriter(stream, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def rate(n, total):
    return 100*n/total if total else None


def case(config):
    out, condition, spacing, seed, end, drain, passengers, vehicles, headway = config
    way = "flagdown" if spacing == 0 else "stops"
    folder = Path(out) / condition / f"{spacing or 'flagdown'}" / f"seed_{seed}"
    folder.mkdir(parents=True, exist_ok=True)
    result = folder / "result.json"
    key = {"condition": condition, "spacing_m": spacing, "seed": seed, "end_s": end, "drain_s": drain,
           "passengers_per_hour": passengers, "vehicles_per_hour_per_entry": vehicles, "headway_s": headway}
    if result.exists():
        previous = json.loads(result.read_text())
        if all(previous.get(k) == v for k, v in key.items()):
            return previous
    p, v, speed, tau = CONDITIONS[condition]
    inputs = folder / "inputs"
    meta = generate(inputs, spacing or 200, passengers*p, vehicles*v, seed, end, drain, headway, speed, tau)
    for file in ("passengers_flagdown.rou.xml", "passengers_stops.rou.xml"):
        persons = list(ET.parse(inputs / file).getroot().iter("person"))
        assert len(persons) == meta["scheduled_passengers"]
    flag = ET.parse(inputs / "passengers_flagdown.rou.xml").getroot()
    fixed = ET.parse(inputs / "passengers_stops.rou.xml").getroot()
    assert [(x.get("id"), x.get("depart")) for x in flag] == [(x.get("id"), x.get("depart")) for x in fixed]
    assert all(x.find("ride").get("lines") for x in flag)
    assert all(x.find("ride").get("lines") for x in fixed)
    summary = run(way, False, end+drain, False, ["--seed", str(seed)], inputs, folder)
    ps, js, ts = (summary[k] for k in ("passengers", "jeepneys", "other_traffic"))
    assert 0 <= ps["arrived"] <= meta["scheduled_passengers"]
    assert 0 <= ts["trips"] <= meta["scheduled_other_vehicles"]
    if meta["scheduled_passengers"] == 0:
        assert ps["arrived"] == 0 and js["stops"] == 0
    if meta["scheduled_other_vehicles"] == 0:
        assert ts["trips"] == 0
    if way == "stops":
        allowed = {x.get("id") for x in ET.parse(inputs / "jeepney_stops.add.xml").getroot().iter("busStop")}
        for stop in ET.parse(folder / "stops.xml").getroot().iter("stopinfo"):
            if stop.get("type") == "jeepney" and stop.get("state") != "skippedOnDemand":
                assert stop.get("busStop") in allowed, f"Unexpected jeepney stop: {stop.attrib}"
    row = dict(key, mode=way, stop_count=meta["stop_count"] if spacing else 0,
               scheduled_passengers=meta["scheduled_passengers"], arrived_passengers=ps["arrived"],
               completion_pct=rate(ps["arrived"], meta["scheduled_passengers"]), door_min=ps["door_to_door_min"],
               wait_min=ps["wait_min"], walk_min=(ps["walk_to_jeepney_min"]+ps["walk_from_jeepney_min"] if ps["arrived"] else None),
               actual_walk_m=ps["walk_distance_m"],
               planned_walk_m=meta["planned_walk_m"] if spacing else (0 if meta["scheduled_passengers"] else None),
               max_planned_walk_m=meta["max_planned_walk_m"] if spacing else (0 if meta["scheduled_passengers"] else None),
               jeepney_trip_min=js["trip_min"], jeepney_stops=js["stops"], jeepney_trips=js["trips"],
               stops_per_trip=js["stops"]/js["trips"] if js["trips"] else None,
               scheduled_other_vehicles=meta["scheduled_other_vehicles"], completed_other_vehicles=ts["trips"],
               other_completion_pct=rate(ts["trips"], meta["scheduled_other_vehicles"]), other_loss_s=ts["time_loss_s"],
               collisions=summary["collisions"], teleports=summary["teleports"], verification="passed")
    result.write_text(json.dumps(row, indent=2), encoding="utf-8")
    return row


def interval(values):
    values = [x for x in values if x is not None]
    n = len(values)
    if not n:
        return None, None, None, 0
    m = statistics.mean(values)
    sd = statistics.stdev(values) if n > 1 else None
    critical = 2.045 if n >= 30 else (2.262 if n >= 10 else None)
    half = critical*sd/math.sqrt(n) if critical is not None and sd is not None else None
    return m, sd, half, n


def analyze(rows, out, max_walk, min_completion, weight):
    groups = {}
    for r in rows:
        groups.setdefault((r["condition"], r["spacing_m"]), []).append(r)
    summaries, differences, optimum = [], [], []
    for (condition, spacing), subset in sorted(groups.items()):
        row = {"condition": condition, "spacing_m": spacing, "runs": len(subset)}
        for metric in METRICS:
            m, sd, ci, n = interval([r[metric] for r in subset])
            row.update({metric+"_mean": m, metric+"_sd": sd, metric+"_ci95_halfwidth": ci, metric+"_n": n})
        summaries.append(row)
        if spacing and (condition, 0) in groups:
            baseline = {r["seed"]: r for r in groups[condition, 0]}
            diff = {"condition": condition, "spacing_m": spacing}
            for metric in METRICS:
                values = [r[metric]-baseline[r["seed"]][metric] for r in subset if r["seed"] in baseline and r[metric] is not None and baseline[r["seed"]][metric] is not None]
                m, sd, ci, n = interval(values)
                diff.update({metric+"_delta": m, metric+"_ci95_halfwidth": ci, metric+"_n": n})
            differences.append(diff)
    write_csv(out/"summary.csv", summaries)
    write_csv(out/"paired_differences.csv", differences)
    for condition in sorted({r["condition"] for r in summaries}):
        options = [r for r in summaries if r["condition"] == condition and r["spacing_m"]]
        base = next((r for r in summaries if r["condition"] == condition and not r["spacing_m"]), None)
        feasible = []
        if base and all(base[k+"_mean"] is not None and base[k+"_mean"] > 0 for k in ("other_loss_s", "door_min")):
            for r in options:
                keys = ("planned_walk_m", "completion_pct", "other_completion_pct", "other_loss_s", "door_min")
                if any(r[k+"_mean"] is None for k in keys):
                    continue
                if r["planned_walk_m_mean"] <= max_walk and min(r["completion_pct_mean"], r["other_completion_pct_mean"]) >= min_completion:
                    score = weight*r["other_loss_s_mean"]/base["other_loss_s_mean"] + (1-weight)*r["door_min_mean"]/base["door_min_mean"]
                    feasible.append((score, r["spacing_m"]))
        feasible.sort()
        optimum.append({"condition": condition, "traffic_weight": weight, "max_mean_walk_m": max_walk,
                        "minimum_completion_pct": min_completion, "best_spacing_m": feasible[0][1] if feasible else None,
                        "objective_score": feasible[0][0] if feasible else None, "feasible_configurations": len(feasible),
                        "status": "preliminary" if min((r["runs"] for r in options + ([base] if base else [])), default=0) < 30 else "evaluated"})
    write_csv(out/"optimization.csv", optimum)
    sensitivity = []
    for condition in sorted({r["condition"] for r in summaries}):
        base = next((r for r in summaries if r["condition"] == condition and not r["spacing_m"]), None)
        if not base or not all(base[k+"_mean"] is not None and base[k+"_mean"] > 0 for k in ("other_loss_s", "door_min")):
            continue
        for w in (.25, .5, .75):
            candidates = []
            for r in summaries:
                if r["condition"] != condition or not r["spacing_m"]:
                    continue
                a, b, c, d, e = (r[k+"_mean"] for k in ("planned_walk_m", "completion_pct", "other_completion_pct", "other_loss_s", "door_min"))
                if None not in (a,b,c,d,e) and a <= max_walk and min(b,c) >= min_completion:
                    candidates.append((w*d/base["other_loss_s_mean"]+(1-w)*e/base["door_min_mean"], r["spacing_m"]))
            best = min(candidates) if candidates else (None,None)
            sensitivity.append({"condition": condition, "traffic_weight": w, "best_spacing_m": best[1], "objective_score": best[0]})
    write_csv(out/"weight_sensitivity.csv", sensitivity)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    for condition in sorted({r["condition"] for r in summaries}):
        subset = [r for r in summaries if r["condition"] == condition]
        for metric, label in (("other_loss_s", "Other vehicle time loss (s)"), ("door_min", "Passenger door-to-door time (min)"), ("planned_walk_m", "Mean planned walking distance (m)"), ("completion_pct", "Passenger completion (%)"), ("stops_per_trip", "Jeepney stops per completed trip")):
            fig, ax = plt.subplots(figsize=(8, 4.5))
            valid = [r for r in subset if r[metric+"_mean"] is not None]
            ax.bar(["Flag-down" if not r["spacing_m"] else str(r["spacing_m"])+" m" for r in valid], [r[metric+"_mean"] for r in valid], yerr=[r[metric+"_ci95_halfwidth"] or 0 for r in valid], capsize=4)
            ax.set(ylabel=label, xlabel="Stop spacing", title=condition.title()+" — "+label)
            fig.tight_layout()
            fig.savefig(out/f"{condition}_{metric}.png", dpi=150)
            plt.close(fig)
        fig, ax = plt.subplots(figsize=(7,5))
        for r in subset:
            x, y = r["planned_walk_m_mean"], r["other_loss_s_mean"]
            if x is not None and y is not None:
                ax.scatter(x,y)
                ax.annotate("Flag-down" if not r["spacing_m"] else str(r["spacing_m"])+" m", (x,y), xytext=(4,5), textcoords="offset points")
        ax.set(xlabel="Mean planned walking distance (m)", ylabel="Other vehicle time loss (s)", title=condition.title()+" — Accessibility versus congestion")
        fig.tight_layout()
        fig.savefig(out/f"{condition}_tradeoff.png", dpi=150)
        plt.close(fig)


def verification(out, seed, headway):
    rows = []
    for name, p, v in (("zero_passengers", 0, 120), ("zero_private_traffic", 240, 0)):
        for spacing in (0, 200):
            row = case((str(out/"verification"/name), "normal", spacing, seed, 1800, 1800, p, v, headway))
            rows.append(dict(check=name, **row))
    write_csv(out/"verification.csv", rows)


def main():
    ap = argparse.ArgumentParser(description="Monte Carlo parameter search for jeepney stop spacing")
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--spacing", nargs="+", type=int, default=[100, 200, 300, 400, 500])
    ap.add_argument("--conditions", nargs="+", choices=CONDITIONS, default=["normal", "rain", "peak"])
    ap.add_argument("--end", type=int, default=3600)
    ap.add_argument("--drain", type=int, default=1800)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--passengers", type=float, default=240)
    ap.add_argument("--vehicles", type=float, default=120)
    ap.add_argument("--headway", type=int, default=300)
    ap.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    ap.add_argument("--output", type=Path, default=ROOT/"results")
    ap.add_argument("--max-walk", type=float, default=400)
    ap.add_argument("--min-completion", type=float, default=95)
    ap.add_argument("--traffic-weight", type=float, default=.5)
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--skip-verification", action="store_true")
    args = ap.parse_args()
    if not 1 <= args.runs or args.workers < 1 or not 0 <= args.traffic_weight <= 1 or not 0 <= args.min_completion <= 100 or args.max_walk < 0 or any(not 50 <= s <= 500 for s in args.spacing):
        ap.error("Invalid experiment parameters")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if not args.skip_verification or args.verify_only:
        verification(out, args.seed, args.headway)
    if args.verify_only:
        return
    configs = [(str(out), c, s, seed, args.end, args.drain, args.passengers, args.vehicles, args.headway) for c in dict.fromkeys(args.conditions) for s in [0]+sorted(set(args.spacing)) for seed in range(args.seed,args.seed+args.runs)]
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(case, c): c for c in configs}
        for future in as_completed(pending):
            rows.append(future.result())
            print(f"{len(rows)}/{len(configs)} completed", flush=True)
    rows.sort(key=lambda r: (r["condition"], r["spacing_m"], r["seed"]))
    write_csv(out/"runs.csv", rows)
    analyze(rows, out, args.max_walk, args.min_completion, args.traffic_weight)


if __name__ == "__main__":
    main()
