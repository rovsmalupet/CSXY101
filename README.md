# Jeepney ABM: Macabling, Pooc and Balibago

A small SUMO simulation of three barangays of Santa Rosa, Laguna: **Macabling, Pooc (Pook) and
Balibago**. It has only the roads jeepneys run on there, cut at the barangay boundaries, the
jeepneys driving them in both directions, random passengers riding them, and a little other traffic.

It compares two ways jeepneys pick up passengers: **at fixed stops** about every 200 m, or **by
flag-down**, wherever a passenger is waiting.

- Scope: selected roads in these three barangays, not the whole city.
- Study goal: balance traffic flow and passenger walking distance (SDG 11).

## Run it

- [SUMO](https://eclipse.dev/sumo/) (tested with 1.27.0), with `sumo` and `sumo-gui` on PATH.
- Python 3.10 or later.
- Set `SUMO_HOME` if the SUMO tools are not found.
- From this folder, install the Python packages:

```bash
python -m pip install -r requirements.txt
```

Run either pickup policy:

```bash
python run.py flagdown      # opens sumo-gui, press play: passengers flag jeepneys down
python run.py stops         # opens sumo-gui, press play: jeepneys stop only at the pickup spots
python run.py compare       # both, without a window, one after the other, and a table of both
```

- The simulation runs a whole day (0 to 86,400 s). Add `--end 3600` to stop after one hour.
- `--nogui` runs one way without a window. `--log` prints every flag-down, boarding and drop-off.
- Each run writes `output/<way>/`:
  - `tripinfo.xml`: every vehicle's trip, and every passenger's walks, wait and ride;
  - `stops.xml`: every jeepney stop;
  - `summary.json`: the numbers in the table;
  - `sumo.log`: standard output;
  - `sumo-errors.log`: warnings and errors.
- `compare` also writes `output/comparison.csv`.
- Any other option goes to SUMO, for example `--seed 7`.

`sumo-gui -c jeepney.sumocfg` opens the roads with only the jeepneys and the other traffic, without passengers.

## The roads

| Road | Length | Barangays |
|---|---|---|
| National Highway 1 | 1.63 km | Macabling, Pooc, Balibago |
| Felix Reyes Street | 1.94 km | Balibago |
| Rizal Boulevard | 0.93 km | Pooc, Balibago |

- Both directions of each road, with their lanes and sidewalks from OpenStreetMap.
- Speed limits: 40 km/h on national roads and 30 km/h on city streets, unless OpenStreetMap says otherwise (RA 4136, JMC 2018-001).
- Seven traffic lights. Every side street was removed, so six of them only stop traffic for the crosswalk, 10 s every 90 s. The light where National Highway 1 meets Felix Reyes Street keeps its full cycle.
- National Highway 1 is the boundary between Macabling and Labas for about 800 m. So a road counts as inside when it is within 10 m of the three barangays. Each road end is therefore 10 m past the boundary.
- Other main roads in these barangays have no jeepney line in the source data (below), so they're left out. These are Mamplasan Road, RSBS Boulevard and Macabling Road.

## The jeepneys

Six lines, each road route in both directions. Each line runs one jeepney every 5 minutes, all
day.

| Line | Route | Length | Time (no other traffic) |
|---|---|---|---|
| `N1_S`, `N1_N` | National Highway 1 | 1.8 km | about 3 min |
| `RIZ-FRS_S`, `RIZ-FRS_N` | Rizal Boulevard and Felix Reyes Street | 2.8–3.0 km | about 5.5 min |
| `RIZ-N1_S`, `RIZ-N1_N` | Rizal Boulevard and National Highway 1 | 1.2–1.3 km | about 2.5 min |

- Vehicle type `jeepney`: 7 m long, 2.1 m wide, 22 seats, top speed 60 km/h, yellow.
- Jeepneys enter at one road end already moving, as if they came from outside, and leave at the other end.
- They pick up and drop off passengers in one of the two ways below.

To change how often jeepneys come, edit `period` (seconds) in each `<flow>` of `demand/jeepneys.rou.xml`.

## The passengers

Random passengers, 240 an hour on average (one every 15 s), all day: 5,657 in a day. Each one
appears at a random time, at a random point by one of the jeepney roads. They are going to a
random point at least 300 m further along a line. **Both ways have exactly the same passengers.**
Only how they get on and off differs.

### Fixed stops: `python run.py stops`

- 44 pickup spots, about every 200 m along each line (`network/jeepney_stops.add.xml`). Lines on the same road share its spots.
- A passenger walks along the sidewalk to the spot nearest them and takes the first jeepney going their way that has a free seat (any line that stops at both spots). They get off at the spot nearest where they are going and walk the rest.
- A jeepney stops at a spot only when someone is waiting there for it, or someone on board gets off there (SUMO's on-demand stops).

### Flag-down: `python run.py flagdown`

A passenger waits by the road where they are. `run.py` makes the jeepneys stop for them, with a
simpler version of the thesis's flag-down controller (`starosa_bayan/run.py`):

- A waiting passenger flags the nearest jeepney going their way that:
  - is within 200 m,
  - has a free seat (seats promised to other passengers count as taken),
  - and can still stop in time.
- That jeepney gets two stops: beside the passenger, and where they are going. SUMO only lets a passenger on a jeepney that will stop where they are going.
- A full jeepney drives past. If the flagged jeepney drives past anyway, or the passenger gets on another one, its stops are cancelled and they flag the next one.
- Jeepneys stop nowhere else. Nobody walks: passengers get off right where they are going.
- Unlike the thesis's controller, passengers don't flag while still walking, and there is no event log beyond SUMO's outputs.

In both ways, a jeepney stops for at least 5 s, plus 2 s for each passenger getting on.

## Comparing them

Original team-reported full-day comparison (seed 42; runtime depends on the computer):

| | Fixed stops | Flag-down |
|---|---:|---:|
| Passengers who arrived (of 5,657) | 5,637 | 5,638 |
| Walk to the jeepney (mean) | 0.74 min | 0 |
| Wait by the road (mean) | 2.42 min | 2.56 min |
| Wait by the road (longest) | 6.65 min | 7.83 min |
| Ride (mean) | 1.87 min | 2.13 min |
| Walk from the jeepney (mean) | 0.86 min | 0 |
| **Door to door (mean)** | **5.89 min** | **4.69 min** |
| Jeepney stops | 7,371 | 10,370 |
| Jeepney stop (mean) | 5.2 s | 5.0 s |
| Jeepney trip (mean) | 4.87 min | 5.18 min |
| Car and motorcycle time loss (mean) | 52.9 s | 53.3 s |
| Collisions (SUMO warnings) | 1 | 5 |

- **Passengers:** with flag-down, door to door is 1.2 min (20%) shorter, because nobody walks to or from a spot. They wait a little longer (8 s on average) and ride longer (16 s).
- **Jeepneys:** with flag-down, jeepneys stop 41% more often (where each passenger is, instead of at shared spots), so each trip takes 0.3 min (6%) longer.
- **Other traffic:** barely affected either way.
- The 20 or so passengers who didn't arrive were still on their way when the day ended.

These numbers are from one run with stand-in demand (240 passengers and 480 vehicles an hour), not a calibrated result.

## Try other stop spacings

```bash
python tools/make_demand.py --spacing 300 --seed 42 --end 3600 --drain 1800
python run.py compare --inputs generated --end 5400 --seed 42
```

- Saves new inputs in `generated/`; keeps the bundled inputs unchanged.
- Same passengers and private-vehicle departures for both pickup policies.
- Demand ends after one hour; jeepneys keep running for 30 more minutes to finish trips.
- Generated fixed-stop passengers use the ordered stop pair with the shortest estimated total walk.
- `--passengers`: total passenger arrivals per hour.
- `--vehicles`: cars and motorcycles per hour **at each road entry**.
- `--headway`: seconds between jeepneys on each line (default 300).

## Repeated experiments

```bash
python experiments.py --verify-only
python experiments.py --runs 1 --conditions normal --output pilot_results
python experiments.py --runs 30 --workers 4
```

| Setting | Default |
|---|---|
| Pickup policies | Flag-down; fixed stops at 100, 200, 300, 400 and 500 m |
| Conditions | Normal, rain and peak demand |
| Repetitions | 30 random seeds per combination: 540 runs, plus four verification runs |
| Time | One hour of demand, then 30 minutes to finish trips |
| Rain | Motorized lane speeds at 70%; reaction time 1.5 s |
| Peak | 1.5 times passenger demand; twice private traffic |

- Rain and peak settings are assumptions, not measured local conditions.
- Monte Carlo: repeat each combination with different random seeds to measure variation.
- Verification: zero passengers and zero private traffic, each under both policies.
- Results go in `results/`: run records, means, confidence intervals, paired comparisons and PNG charts.
- Search: best of the five tested spacings, weighting traffic delay and passenger journey time equally.
- Limits: mean planned walk at most 400 m; passenger and private-vehicle completion at least 95%.
- Change `--traffic-weight`, `--max-walk` or `--min-completion` to test those assumptions.
- A search score above 1 is worse than flag-down under the chosen weights.
- Completed runs are reused; use a new `--output` folder after changing code.

## Progress and limits

- Passed: a one-hour comparison of the original model, four extreme-condition checks and all 18 one-seed pilot cases.
- Pilot: all scheduled passengers and private vehicles finished; two cases recorded one collision warning each.
- Still needed: investigate warnings, run 30–50 seeds per combination, and finish the report and presentation.
- Real geography is included; hourly demand and travel times still need local measurements.
- Reported vehicle counts have no supplied raw records, survey dates or observation periods.
- The best tested spacing is not proof of globally optimal stop placement or an improvement over flag-down.
- Confirm SUMO with the instructor: the proposal names it, but the specification lists other toolkits.

## Other traffic

A little other traffic, so the jeepneys aren't alone on the road. 120 vehicles an hour come in at
each of the four road ends (National Highway 1 north and south, Rizal Boulevard and Felix Reyes
Street), 480 an hour in all, at random times. Each goes out at one of the other three road ends.

- 70% are motorcycles and 30% cars, the share in the thesis's Balibago traffic count.
- They use the thesis's `car` and `motorcycle` types. Motorcycles can squeeze past jeepneys in the same lane (sublanes).
- They enter already moving, like the jeepneys.
- SUMO warns of a few collisions a day (table above). They happen when a car moves in beside a jeepney slowing down to stop (sublanes). Collisions only give a warning (`collision.action`): nobody is removed.

- To change demand: `python tools/make_demand.py --passengers 120 --vehicles 60 --end 3600 --drain 1800`.
- Run the new inputs with `python run.py compare --inputs generated --end 5400`.
- Passenger rate is total; private-vehicle rate is per road entry.

## Files

| File | What it is |
|---|---|
| `run.py` | Runs either way (with the flag-down controller) or compares both |
| `experiments.py` | Repeats scenarios, checks behavior and searches stop spacings |
| `requirements.txt` | Python packages |
| `data/traffic_mix.csv` | Reported Balibago vehicle counts; raw observations not supplied |
| `jeepney.sumocfg` | What both ways share: the roads, jeepneys and other traffic, one whole day, sublanes of 0.4 m |
| `network/santarosa_3brgy.net.xml` | The roads |
| `network/barangays.poly.xml` | The three barangay outlines, drawn in sumo-gui |
| `network/jeepney_stops.add.xml` | Fixed stops: the 44 pickup spots |
| `demand/jeepneys.rou.xml` | The jeepney type, the six routes and a flow for each |
| `demand/jeepneys_stops.rou.xml` | Fixed stops: the same jeepneys, with an on-demand stop at every spot they pass |
| `demand/passengers_stops.rou.xml` | Fixed stops: the passengers, walking to and from the spots |
| `demand/passengers_flagdown.rou.xml` | Flag-down: the same passengers, waiting where they are |
| `demand/traffic.rou.xml` | The car and motorcycle types and their flows between the road ends |
| `data/barangays.geojson` | The three barangay boundaries (longitude, latitude) |
| `tools/build_from_thesis.py` | How the roads and jeepneys were made (below) |
| `tools/make_demand.py` | How the pickup spots, passengers and other traffic were made (below) |

## How it was made

`tools/build_from_thesis.py` takes the SUMO network and jeepney lines of the PASADA thesis
project (its `starosa_bayan` folder). It keeps only the edges those lines drive, plus the other
direction of each road. It cuts them where they leave the three barangays and writes the roads,
the jeepneys and `jeepney.sumocfg`. It isn't needed to run the simulation. To make the files
again, with SUMO, `shapely` and `pyproj` installed:

```bash
python tools/build_from_thesis.py --thesis ../PASADA-abm-starosa-bayan/starosa_bayan
```

- `tools/make_demand.py` makes the pickup spots, jeepneys with stops, passengers and other traffic.
- New files go in `generated/`; the same seed and settings give the same demand.
- Run it after rebuilding the network, then use `--inputs generated` as shown above.

## Sources

- Roads: © OpenStreetMap contributors, ODbL. Downloaded 2026-10-16.
- Barangay boundaries: NAMRIA and PSA, via OCHA's COD-AB on HDX, CC BY-IGO 3.0. Valid on 2025-02-13.
- Jeepney routes: the PASADA thesis project's lines, from a group member who lives in the area.
