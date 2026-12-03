"""Graphs of results/<label>/optimal_check.csv (made by tools/run_all.py), as PNGs beside it.

    python tools/make_graphs.py                      # results/0700-1000
    python tools/make_graphs.py results/whole_day

Needs matplotlib (pip install matplotlib). With several seeds, each point is the mean over seeds.
"""

import csv
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INK, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e4e4e4"
RRL_M = 680                                         # mean walking distance, TSSP 2022 (Metro Manila)

plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED,
    "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True, "legend.frameon": False,
    "figure.dpi": 100, "savefig.dpi": 200,
})


def num(x):
    return float(x) if x not in ("", None) else None


def load(folder):
    rows = list(csv.DictReader(open(folder / "optimal_check.csv", encoding="utf-8")))
    groups = defaultdict(list)
    for r in rows:
        groups[num(r["spacing_m"]) or 0].append(r)

    def mean(rs, key):
        v = [num(r[key]) for r in rs if num(r[key]) is not None]
        return sum(v) / len(v) if v else None
    flag = groups.pop(0, None)
    spacings = sorted(groups)
    get = lambda key: [mean(groups[s], key) for s in spacings]       # noqa: E731
    base = (lambda key: mean(flag, key)) if flag else (lambda key: None)  # noqa: E731
    seeds = len({r["seed"] for r in rows})
    return spacings, get, base, seeds


def line(ax, x, y, color, label, marker="o"):
    pts = [(a, b) for a, b in zip(x, y) if b is not None]
    ax.plot([a for a, _ in pts], [b for _, b in pts], color=color, lw=2, marker=marker, ms=5,
            markeredgecolor="white", markeredgewidth=1, label=label, zorder=3)


def ref(ax, y, color, text):
    if y is None:
        return
    ax.axhline(y, color=color, lw=1.4, ls=(0, (5, 4)), zorder=2)
    ax.annotate(text, xy=(0.0, y), xycoords=("axes fraction", "data"), xytext=(4, 4),
                textcoords="offset points", ha="left", va="bottom", fontsize=8.5, color=MUTED)


def finish(ax, fig, title, ylabel, note, out, legend="best"):
    ax.set_title(title, loc="left", fontsize=12, color=INK, fontweight="bold",
                 pad=30 if len(ax.get_legend_handles_labels()[0]) > 1 else 12)
    ax.set_xlabel("Distance between designated stops (m)")
    ax.set_ylabel(ylabel)
    ax.set_xticks(range(0, 2001, 200))
    ax.set_xlim(0, 2050)
    if len(ax.get_legend_handles_labels()[0]) > 1:          # one series: the title names it
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=3, fontsize=9, borderaxespad=0.2)
    fig.text(0.01, 0.01, note, fontsize=7.5, color=MUTED, ha="left", va="bottom")
    fig.tight_layout(rect=(0, 0.07 if "\n" in note else 0.04, 1, 1))
    fig.savefig(out)
    plt.close(fig)
    print("Wrote", out.relative_to(HERE))


def main(folder):
    x, get, base, seeds = load(folder)
    window = folder.name.replace("-", "–") if folder.name != "whole_day" else "whole day"
    if "–" in window:
        a, b = window.split("–")
        window = f"{a[:2]}:{a[2:]}–{b[:2]}:{b[2:]}"
    note = (f"Simulation {window}, {'mean of ' + str(seeds) + ' seeds' if seeds > 1 else '1 seed'}. "
            "Dashed lines: flag-down (current system).")

    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    line(ax, x, get("private_vehicles_speed_kmh"), BLUE, "Private vehicles (cars + motorcycles)")
    line(ax, x, get("jeepneys_speed_kmh"), ORANGE, "Jeepneys", marker="s")
    ref(ax, base("private_vehicles_speed_kmh"), BLUE, "flag-down: private vehicles")
    ref(ax, base("jeepneys_speed_kmh"), ORANGE, "flag-down: jeepneys")
    finish(ax, fig, "Average speed by stop spacing", "Average speed (km/h)", note, folder / "graph_1_speed.png",
           legend="upper left")

    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    line(ax, x, get("private_vehicles_travel_time_min"), BLUE, "Private vehicles (cars + motorcycles)")
    line(ax, x, get("jeepneys_travel_time_min"), ORANGE, "Jeepneys", marker="s")
    ref(ax, base("private_vehicles_travel_time_min"), BLUE, "flag-down: private vehicles")
    ref(ax, base("jeepneys_travel_time_min"), ORANGE, "flag-down: jeepneys")
    finish(ax, fig, "Average travel time by stop spacing", "Average travel time (min)", note,
           folder / "graph_2_travel_time.png")

    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    line(ax, x, get("passenger_walk_to_the_road_m"), BLUE, "Walk to the jeepney")
    line(ax, x, get("passenger_walk_from_the_jeepney_m"), ORANGE, "Walk from the jeepney", marker="s")
    line(ax, x, get("passenger_walk_total_m"), AQUA, "Total walk", marker="D")
    ax.axhline(RRL_M, color=INK, lw=1.2, ls=(0, (2, 3)), zorder=2)
    ax.annotate(f"{RRL_M} m: average walking distance (TSSP 2022)", xy=(0.0, RRL_M),  # noqa: E501
                xycoords=("axes fraction", "data"), xytext=(4, 4), textcoords="offset points",
                fontsize=8.5, color=MUTED)
    finish(ax, fig, "Passenger walking distance by stop spacing", "Average walking distance (m)",
           note.replace("Dashed lines: flag-down (current system).",
                        f"Flag-down: {base('passenger_walk_total_m') or 0:.0f} m total walk. "
                        "Along the main road only (home to road not simulated).\n"
                        "Where a route has one stop (1800 m and up here) no one rides within the area: "
                        "walk to the jeepney is then only those riding out of it."),
           folder / "graph_3_walking.png")

    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    walked = get("walked_the_whole_way")
    ax.bar(x, [w or 0 for w in walked], width=60, color=BLUE, zorder=3, label="Passengers")
    finish(ax, fig, "Passengers who walked the whole way (no useful stop near)", "Passengers", note.replace(
        "Dashed lines: flag-down (current system).", "Flag-down: 0."), folder / "graph_4_walked_whole_way.png")

    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    line(ax, x, get("passenger_wait_min"), BLUE, "Passengers on the street")
    ref(ax, base("passenger_wait_min"), BLUE, "flag-down")
    ax.set_ylim(bottom=0)
    finish(ax, fig, "Average waiting time of passengers on the street", "Average wait (min)", note,
           folder / "graph_5_waiting.png")


if __name__ == "__main__":
    main(HERE / (sys.argv[1] if len(sys.argv) > 1 else "results/0700-1000"))
