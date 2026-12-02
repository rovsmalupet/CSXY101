"""Run the jeepney simulation for a set of stop spacings and summarize results."""

import argparse
import csv
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
OUT = HERE / "results" / "spacing_sweep"
GENERATED = [
    HERE / "network" / "jeepney_stops.add.xml",
    HERE / "demand" / "jeepneys.rou.xml",
    HERE / "demand" / "passengers.rou.xml",
    HERE / "demand" / "traffic.rou.xml",
]
SPACINGS = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 1000]


def mean(values):
    return sum(values) / len(values) if values else 0.0


def read_metrics(directory):
    trips = [e.attrib for e in ET.parse(directory / "tripinfo.xml").getroot().iter("tripinfo")]
    jeep = [t for t in trips if t.get("vType") == "jeepney"]
    other = [t for t in trips if t.get("vType") in {"car", "motorcycle"}]
    people = list(ET.parse(directory / "personinfo.xml").getroot().iter("personinfo"))
    waits, walk_by_person = [], {}
    for person in people:
        person_walk = 0.0
        if "waitingTime" in person.attrib:
            waits.append(float(person.attrib["waitingTime"]))
        for child in person:
            if child.tag == "walk":
                if "routeLength" in child.attrib:
                    person_walk += float(child.attrib["routeLength"])
                elif "distance" in child.attrib:
                    person_walk += float(child.attrib["distance"])
        walk_by_person[person.get("id", str(len(walk_by_person)))] = person_walk
    stops = [e.attrib for e in ET.parse(directory / "stopinfo.xml").getroot().iter("stopinfo")]
    jeep_stops = [s for s in stops if s.get("type") == "jeepney" and s.get("state") != "skippedOnDemand"]
    potential_stops = sum(1 for _ in ET.parse(directory / "inputs" / "jeepney_stops.add.xml").getroot().iter("busStop"))

    def avg(rows, key):
        return mean([float(r[key]) for r in rows if key in r])

    return {
        "spacing_m": directory.name.removeprefix("spacing_"),
        "potential_stops": potential_stops,
        "jeepney_trips_completed": len(jeep),
        "jeepney_avg_trip_s": round(avg(jeep, "duration"), 2),
        "jeepney_avg_time_loss_s": round(avg(jeep, "timeLoss"), 2),
        "other_vehicle_trips_completed": len(other),
        "other_vehicle_avg_trip_s": round(avg(other, "duration"), 2),
        "other_vehicle_avg_time_loss_s": round(avg(other, "timeLoss"), 2),
        "passengers_completed": len(people),
        "passenger_avg_wait_s": round(mean(waits), 2),
        "passenger_avg_walk_m_per_person": round(mean(list(walk_by_person.values())), 2),
        "jeepney_stop_events": len(jeep_stops),
        "jeepney_stop_duration_s": round(sum(float(s.get("ended", 0)) - float(s.get("started", 0))
                                              for s in jeep_stops), 2),
    }


def write_metrics(rows):
    if not rows:
        raise RuntimeError("No completed scenario outputs were found")
    csv_path = OUT / "metrics.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nDone. Comparison table: {csv_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sumo", default=shutil.which("sumo") or "sumo", help="SUMO command or executable path")
    parser.add_argument("--end", type=int, default=86400, help="simulation end time in seconds (default: full day)")
    parser.add_argument("--metrics-only", action="store_true", help="rebuild metrics.csv from completed scenario outputs")
    args = parser.parse_args()
    if args.end <= 0:
        parser.error("--end must be greater than zero")
    OUT.mkdir(parents=True, exist_ok=True)
    if args.metrics_only:
        rows = [read_metrics(OUT / f"spacing_{spacing}") for spacing in SPACINGS
                if (OUT / f"spacing_{spacing}" / "tripinfo.xml").exists()]
        write_metrics(rows)
        return
    backups = {path: path.read_bytes() for path in GENERATED}
    rows = []
    try:
        for spacing in SPACINGS:
            scenario = OUT / f"spacing_{spacing}"
            inputs = scenario / "inputs"
            scenario.mkdir(parents=True, exist_ok=True)
            inputs.mkdir(exist_ok=True)
            print(f"\n=== Stop spacing: {spacing} m ===", flush=True)
            subprocess.run([sys.executable, str(HERE / "tools" / "make_demand.py"), "--spacing", str(spacing)],
                           cwd=HERE, check=True)
            for src in GENERATED:
                shutil.copy2(src, inputs / src.name)
            command = [args.sumo, "-c", "jeepney.sumocfg", "--end", str(args.end), "--no-step-log", "true",
                       "--tripinfo-output", str(scenario / "tripinfo.xml"),
                       "--personinfo-output", str(scenario / "personinfo.xml"),
                       "--stop-output", str(scenario / "stopinfo.xml")]
            subprocess.run(command, cwd=HERE, check=True)
            row = read_metrics(scenario)
            rows.append(row)
            print("Metrics: " + ", ".join(f"{k}={v}" for k, v in row.items()), flush=True)
    finally:
        for path, contents in backups.items():
            path.write_bytes(contents)

    write_metrics(rows)


if __name__ == "__main__":
    main()
