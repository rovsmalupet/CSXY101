"""Heavier background traffic for the stress scenario: demand/traffic.rou.xml with SCALE times its vehicles.

    python tools/scale_traffic.py --scale 1.5          # writes demand/traffic_x1.5.rou.xml

python run.py --traffic-scale 1.5 (and tools/run_all.py --traffic-scale 1.5) make it themselves when it
is missing. Only the counted and side-road traffic (cars, motorcycles, buses, trucks) changes: the
jeepneys, passengers and riders stay exactly the same.

How: every vehicle stays, and gets int(SCALE - 1) copies, plus one more with probability
(SCALE - 1) - int(SCALE - 1) (so 1.5 gives each vehicle a 50% chance of one copy). A copy takes the
same type and route, with its departure moved by up to COPY_SHIFT_S seconds either way, so the copies
keep the hour-by-hour profile of the counts. Random but fixed (seeded), so every run with the same
scale gets the same vehicles. demand/traffic.rou.xml itself is never changed.
"""

import argparse
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_demand import TRAFFIC  # noqa: E402

COPY_SHIFT_S = 30
VEHICLE = re.compile(r'^(\s*)<vehicle id="([^"]+)"(.*?) depart="([0-9.]+)"(.*)$')


def scaled_path(scale):
    return TRAFFIC.with_name(f"traffic_x{scale:g}.rou.xml")


def make(scale):
    """The traffic file with SCALE times the vehicles: demand/traffic.rou.xml itself for 1."""
    if scale == 1:
        return TRAFFIC
    if scale < 1:
        raise SystemExit("--traffic-scale must be 1 or more")
    out = scaled_path(scale)
    if out.exists():
        return out
    rng = random.Random(f"traffic-scale-{scale:g}")
    extra = scale - 1
    head, vehicles, tail = [], [], []
    for line in TRAFFIC.read_text(encoding="utf-8").splitlines():
        m = VEHICLE.match(line)
        if not m:
            (tail if vehicles else head).append(line)
            continue
        indent, vid, before, depart, after = m.groups()
        depart = float(depart)
        vehicles.append((depart, line))
        for k in range(int(extra) + (rng.random() < extra - int(extra))):
            d = max(0.0, depart + rng.uniform(-COPY_SHIFT_S, COPY_SHIFT_S))
            vehicles.append((d, f'{indent}<vehicle id="{vid}_x{k + 1}"{before} depart="{d:.2f}"{after}'))
    vehicles.sort(key=lambda v: v[0])                # SUMO wants vehicles in order of departure
    note = (f"<!-- Made by tools/scale_traffic.py: demand/traffic.rou.xml with {scale:g} times its vehicles "
            f"(stress scenario). {len(vehicles)} vehicles. -->")
    text = "\n".join(head[:1] + [note] + head[1:] + [v for _, v in vehicles] + tail) + "\n"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, out)                             # whole file at once: runs at once never see half of it
    print(f"Wrote {out.name}: {len(vehicles)} vehicles ({scale:g} x)")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scale", type=float, required=True, help="times the counted traffic, e.g. 1.5")
    make(ap.parse_args().scale)
