# Project progress and change log

> **AI assistants (LLMs): read this whole file before you do anything in this project.** It says what
> the simulation does now, what changed and why, and what is still open. Then read `README.md` for how
> each part works. When you change something, add a dated entry at the top of the change log below,
> saying what changed, why, and which files.

Times are Philippine time (UTC+8). Group: Dompor, Fuentes, Orcullo (CSXY101 Agent-Based Modelling).
The project proposal is a Google Doc kept in step with this file.

## What the project is

An agent-based model in SUMO of jeepneys on National Highway 1 and Rizal Boulevard in Tagapo, Santa Rosa,
Laguna (near SM City Santa Rosa). It compares two setups:

1. **Flag-down (traditional):** passengers wave a jeepney down anywhere by the road.
2. **Designated stops:** jeepneys stop only at stops every *S* metres, and only when someone waits there
   or gets off there.

Research questions: (1) do designated stops improve traffic compared with flag-down, and (2) what stop
spacing balances traffic flow against how far commuters walk.

## Current state (2026-12-03 07:45)

| Part | Now |
|---|---|
| Map | Tagapo's jeepney roads, built from the group's earlier thesis model (PASADA) by `tools/build_from_thesis.py`, plus short side roads at the highway's traffic lights |
| Jeepneys | 22 seats, 7 m, one every 300 s per line (14 line-directions); stop at least 15 s plus 2 s per passenger boarding; see a waving passenger 200 m ahead |
| Passengers on the street | 30% of Tagapo's population a day (Meta 2020 population map: 48,283 people, so 14,462 passengers), spread evenly over the day; each starts from a map cell picked by its number of people, on the nearest jeepney road |
| Their destinations | 50% a random activity location in Tagapo (232 OpenStreetMap places, at least 300 m of riding away), 50% the end of the area or beyond |
| Riders already aboard | Every jeepney enters 60-100% full; riders go to an activity location (50%) or ride out (50%) |
| Other traffic | Cars, motorcycles, buses and trucks at the rates the group's videos counted (`data/traffic_counts.csv`), about 94,000 vehicles a day; side roads add estimated traffic (not counted) |
| Traffic lights | The four lights around SM City Santa Rosa: fixed-time, 30 s green and 30 s red (60 s cycle). The Rizal Boulevard light: vehicle-actuated (no timing data) |
| Time simulated | 07:00-10:00 (morning rush) by default |
| Seeds | Passengers and traffic are fixed (seed 42 in `make_demand.py`); `--seed` changes only driver behaviour, so each seed is the same people with different driving |
| Experiment plan | Flag-down plus stops every 200, 400, ..., 2000 m, 3 seeds each |

How to run:

```powershell
python run.py                                    # sumo-gui, 07:00-10:00, press play
python run.py --spacing 600                      # designated stops every 600 m
python tools/run_all.py --spacings 200 400 600 800 1000 1200 1400 1600 1800 2000 --seeds 42 43 44 --jobs 4
```

`run_all.py` writes `results/0700-1000/optimal_check.csv` (one row per run) and each run's files in
`results/0700-1000/<setup>_seed<N>/`. It skips runs already there.

## Open issues (decide or fix before final results)

- **Northbound highway traffic is about half the video count.** Flag-down, seed 42, 07:10-07:40 at
  Balibago: 1,215 vehicles an hour simulated against 2,421 counted (GEH 28; GEH under 5 is a good match).
  Southbound (GEH 4.3) and Rizal (GEH 3.1) match. Cause: the 30 s / 30 s lights give the highway green only
  half the time. The group needs to check the real light timings or give the highway a longer green.
- **About 1,000 collisions per run** (no teleports), cars against motorcycles inside the five-road
  junction near SM. Needs fixing or explaining.
- **The walk from home to the road is not simulated.** Passengers start at the road, so the walking
  distances leave that part out. Comparing setups is fair; comparing with the 680 m walking average from
  the sources is not.
- **Passengers appear at the same rate all day** (no rush-hour peak), unlike the other traffic.
- **Side-road traffic is a stand-in** (half the thesis's Tagaytay Road gateway rate); no camera counted it.
- **The results report only average walks.** The 85th percentile and the share walking over 1 km
  (needed to test "acceptable walking" against the 680 m and 872.5 m figures) are not computed yet.
- The proposal's title says "Manila"; the study area is Santa Rosa, Laguna.

## Change log (newest first)

### 2026-12-03 08:56, Rovick: full run, flag-down and every 100 m to 1000 m, 3 seeds
- `python tools/run_all.py --spacings 100 200 300 400 500 600 700 800 900 1000 --seeds 42 43 44 --jobs 9`
  (27 new runs in 28 minutes; the sample runs were reused).
- Four runs jammed (other vehicles finishing far below the usual ~13,000): flag-down seed 43, 100 m seed 42,
  500 m seed 43, 1000 m seed 42. A jam leaves stuck vehicles out of the speed averages, so these runs look
  faster. They are left out in `results/0700-1000/without_jammed_runs/` (table and graphs), which the
  proposal doc uses. `results/0700-1000/optimal_check.csv` still has every run.
- Without them: private vehicles 14.8 km/h with flag-down, 16.4-17.8 km/h with stops, rising slowly and
  levelling off from about 700 m; jeepneys 10.1 against 11.9-15.6 km/h. Average walk in all under 680 m at
  every spacing (387 m at 1000 m); passengers walking the whole way: 0 up to 300 m, 27 at 400 m, 352 at 1000 m.
- The doc's "Initial Run" section (written by a group member) concludes about 400 m is optimal; the full
  run's "Research question 2" bullet gives the trade-off. The group still has to decide on one conclusion.

### 2026-12-03 08:10, Rovick: sample run results (`results/0700-1000/`)
Flag-down and stops every 200, 1000 and 2000 m, 07:00-10:00, seeds 42 and 43 (8 runs, 22 minutes with
`--jobs 4`). Means of the two seeds; graphs in `results/0700-1000/graph_*.png`.

| | Flag-down | 200 m | 1000 m | 2000 m |
|---|---|---|---|---|
| Private vehicle speed (km/h) | 14.9 | 16.4 | 19.3 | 17.6 |
| Jeepney speed (km/h) | 9.8 | 12.0 | 17.2 | 16.0 |
| Passenger walk in all (m) | 33 | 129 | 389 | none got off inside |
| Waiting (min) | 1.6 | 1.5 | 1.3 | 1.2 |
| Walked the whole way (of 1,832) | 0 | 0 | 352 (456 m each) | 842 (725 m each) |

- Every spacing tested was faster than flag-down; 1000 m was fastest. Tentative: 2 seeds, 3 spacings.
- Flag-down seed 43 jammed on Rizal Boulevard (no vehicle passed the Rizal camera; 8,938 other vehicles
  finished against about 14,000). 1000 m seed 42 finished fewer trips too (11,679). Speeds count only
  finished trips, so a jam can make a run look faster. Northbound GEH 26-32 in every run (see Open issues).

### 2026-12-03 08:05, Rovick: merged ulannn14's c12bd34 ("fixed error"); results sorted by passenger version
- Kept `tools/make_graphs.py` (graphs of `optimal_check.csv`, `python tools/make_graphs.py`).
- `tools/run_all.py` in c12bd34 never called its run function (an unfinished conflict fix), so it ran
  nothing. Restored the working parallel version and kept its intended change: `optimal_check.csv`
  lists every finished run in the folder, from this or earlier commands.
- The 1100-1900 m results in c12bd34 were made with the **old** passenger files (458 passengers in 3 hours
  at 1400 m, against about 1,500 with the current files), probably because old `demand/stops_*/` folders
  stayed on that computer after git stopped tracking them. They and their graphs were moved to
  `results/0700-1000_old_passengers/`. **If you have old `demand/stops_*/` folders, delete them** so
  `run.py --spacing` rebuilds them from the current passengers.

### 2026-12-03 07:43, Rovick: run several simulations at once (not committed yet)
- `run.py --output DIR` writes a run's files to its own folder (default `output/`).
- `run_all.py --jobs N` runs N simulations at once (default 4), each in `output/runs/<name>/`, then
  copies it to `results/`. It builds every spacing's stop files first, so two runs never build the same ones.
- Why: one run uses one CPU core and takes about 5-6 minutes; the computer has 16 cores. Each run needs
  about 0.4 GB of memory, so 4 at a time is the default; use more if memory allows.

### 2026-12-03 07:45, Rovick: sample run (in progress)
- Flag-down plus stops every 200, 1000 and 2000 m, seeds 42 and 43 (8 runs), to fill the proposal's
  RESULTS section before the full experiment.
- The earlier results (made with 5,804 passengers a day) were moved to `results/0700-1000_old_passengers/`.
  **Do not use them.**

### 2026-12-03 ~07:25, Rovick: proposal Google Doc updated to match the simulation
- 60-100% riders (was 50-100%), 15 s minimum stop (was 5 s), stops 200-2000 m every 200 m with 3 seeds
  (was 100-500 m / 100-2000 m), the 30% passenger rule, 07:00-10:00, video-counted traffic, the 30/30
  lights, and Meta's population map added to the tools.

### 2026-12-03 07:17, Rovick (8210778): passengers from 30% of the population; morning rush by default
- `make_demand.py`: passengers on the street are `POPULATION_SHARE = 0.30` of the people in Meta's 2020
  grid a day (14,462). Before: a fixed 240 an hour (5,804 a day), not tied to the population.
  Why: the group wanted the number grounded in Meta 2020 data.
- `run.py` runs 07:00-10:00 by default (was the whole day from midnight). Why: the study is about the
  morning rush, and the night is empty.
- `demand/stops_*/` is no longer in git (`.gitignore`): `run.py --spacing N` rebuilds it from the current
  passengers. Why: stale copies would silently use old passengers, and they were 20 MB each.

### 2026-12-03 06:24, Rovick (0193e4a): removed the old spacing sweep
- Deleted `tools/run_spacing_sweep.py`, `run_spacing_sweep.bat` and `results/spacing_sweep/`.
- Why: they came from an older version with placeholder traffic (120 vehicles an hour per road end, about
  11,400 a day against about 94,000 now), and the script called options that no longer exist. Use
  `tools/run_all.py`.

### 2026-12-03 04:31, ulannn14 (d474d4f): designated-stop jeepneys
- `run.py --spacing N`: designated stops every N m (`tools/make_stops.py`). Same people as flag-down;
  only where they board and get off changes (nearest stop, or the stop pair with the shortest total walk;
  some walk the whole way if that is shorter). Passengers flag only once at their stop.
- `run.py` writes an `optimal_check` block: speed and travel time of cars, motorcycles and jeepneys, and
  passengers' walk to, walk from, total walk and wait (the proposal's metric tables).
- `tools/run_all.py`: runs flag-down and every spacing with the same seed, into one CSV.

### 2026-12-03 02:29, Rovick (26dc4eb): population passengers, video traffic, side roads, SM lights
- **Other traffic from the group's video counts** (`data/traffic_counts.csv`), per vehicle type and hour,
  in place of random light traffic. Why: to match the videos one to one.
- **Passengers from Meta's 2020 population map** (`data/population.csv`, 2,377 cells in Tagapo) and
  **activity locations** from OpenStreetMap (`data/activity_locations.csv`, 232 places). Each is tied to
  its nearest jeepney road. Why: ground where people come from and go in real data, as the thesis did.
- **Jeepneys enter 60-100% full**, riders going to activity locations or out. Why: the group's choice.
- **Side roads at National Highway 1's traffic lights**, cut 200 m from each light, lanes at least 3 m wide,
  with estimated traffic (peak 150 cars + 150 motorcycles an hour each way on secondary roads, 50 + 50 on
  residential streets). Why: the group wanted traffic at those junctions. The full Tagaytay Road rate
  (300 + 300) jammed the highway in every test, so it was halved.
- **The four lights around SM City Santa Rosa: fixed-time 30 s green, 30 s red.** Why: the group's
  decision. History: first set to 90 s red for the side roads with the highway's red as short as fitted;
  a 90 s / 90 s version carried only about 1,600 of the video's 2,421 vehicles an hour northbound.
  The 30/30 version was not tested before commit; see Open issues.
- `run.py --begin 7:00` to start later; the README got a Seeds section (same seed, same result).

### 2026-12-03 00:49, Rovick (a1a2e5c): Tagapo map with flag-down jeepneys
- The map and jeepney lines rebuilt from the PASADA thesis model (`tools/build_from_thesis.py`).
- `run.py`: the flag-down controller (TraCI). A waiting passenger flags the nearest jeepney of their line
  within 200 m that has a free seat; it stops at least 15 s plus 2 s per passenger.
- Comparison with the videos at each camera, with GEH.

### 2026-11-22 23:07, Rovick (4135473): work in progress ("jep")
- Large rework of `run.py`, `make_demand.py` and the network (see `git show 4135473`).

### 2026-11-19 00:50, Rovick (3f102fc): random passengers and light traffic
- Placeholder passengers and 120 vehicles an hour per road end. Replaced since.

### 2026-11-19 00:16, Rovick (c65bdf6): first version
- Jeepney roads and lines of Macabling, Pooc and Balibago.

## Conventions

- Commit history shows only group members' names: no AI co-author or "generated with" lines in commits.
- Generated files are rebuilt, not edited by hand: `python tools/build_from_thesis.py --thesis
  ../PASADA-abm-starosa-bayan/starosa_bayan` (map and lights), then `python tools/make_demand.py`
  (passengers and traffic).
- `run_all.py` runs each simulation in its own folder (`output/runs/`), so `run.py` or sumo-gui can run
  beside it; they only compete for CPU and memory.
