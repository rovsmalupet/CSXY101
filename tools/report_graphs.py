"""Figures 4 and 5 of the report, from the parameter search results (30 seeds, jammed runs left out).

    python tools/report_graphs.py

Reads results/0700-1000/parameter_search.csv (observed traffic) and
results/0700-1000_traffic_x1.5/parameter_search.csv (1.5x traffic), and writes
results/report_graphs/travel_time.png and walked_whole_way.png. Needs matplotlib.
"""
import csv, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path
HERE = Path(__file__).resolve().parent.parent
obs_f = HERE / "results/0700-1000/parameter_search.csv"
x15_f = HERE / "results/0700-1000_traffic_x1.5/parameter_search.csv"
out = HERE / "results/report_graphs"
out.mkdir(parents=True, exist_ok=True)
def load(f): return list(csv.DictReader(open(f)))
obs, x15 = load(obs_f), load(x15_f)
labels = ["FD"] + [str(int(r["spacing_m"])) for r in obs[1:]]
x = list(range(len(labels)))
GREEN, BROWN, INK, MUTED, GRID = "#0E6B40", "#C47A4E", "#222222", "#555555", "#E3E3E3"
def style(ax, title, ylabel):
    ax.set_title(title, color=INK, fontsize=12, pad=10)
    ax.set_ylabel(ylabel, color=INK, fontsize=10); ax.set_xlabel("FD (flag-down) or tested stop spacing (m)", color=INK, fontsize=10)
    ax.set_xticks(x, labels); ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(axis="y", color=GRID, lw=0.8); ax.set_axisbelow(True)
    for s in ("top", "right"): ax.spines[s].set_visible(False)
    for s in ("left", "bottom"): ax.spines[s].set_color("#BBBBBB")
# Figure: private vehicle travel time, both scenarios, 95% CI
fig, ax = plt.subplots(figsize=(8, 4.2), dpi=200)
for rows, color, marker, ls, name in [(obs, GREEN, "o", "-", "Observed traffic"), (x15, BROWN, "s", "--", "1.5× traffic")]:
    y = [float(r["pv_travel_min"]) for r in rows]; e = [float(r["pv_travel_min_ci95"]) for r in rows]
    ax.errorbar(x, y, yerr=e, color=color, marker=marker, ms=6, lw=2, ls=ls, capsize=3, elinewidth=1, label=name,
                markeredgecolor="white", markeredgewidth=1)
    ax.annotate(name, (x[-1], y[-1]), xytext=(8, 0), textcoords="offset points", va="center", fontsize=9, color=INK)
style(ax, "Private-vehicle travel time by setup", "Average travel time (min)")
ax.set_xlim(-0.5, len(x) + 0.9)
ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=2, frameon=False, fontsize=9)
fig.tight_layout(); fig.savefig(f"{out}/travel_time.png"); plt.close(fig)
# Figure: passengers who walked the whole way (same under both traffic levels)
fig, ax = plt.subplots(figsize=(8, 4.2), dpi=200)
y = [float(r["walked_whole_way"]) for r in obs]
ax.plot(x, y, color=GREEN, marker="o", ms=6, lw=2, markeredgecolor="white", markeredgewidth=1)
for xi, yi in zip(x, y):
    if yi > 0 or xi == 0:
        ax.annotate(f"{yi:.0f}", (xi, yi), xytext=(0, 8), textcoords="offset points", ha="center", fontsize=8.5, color=INK)
style(ax, "Passengers who walked the whole way, by setup", "Passengers (of 1,832)")
ax.set_ylim(0, max(y) * 1.15)
fig.tight_layout(); fig.savefig(f"{out}/walked_whole_way.png"); plt.close(fig)
print("ok")
