# Jeepney ABM: Tagapo

A small SUMO simulation of barangay **Tagapo**, Santa Rosa, Laguna. It has only the two roads
jeepneys run on there, **National Highway 1 and Rizal Boulevard**, each going on 200 m past Tagapo's
boundary, and the jeepneys driving them in both directions. **SM City Santa Rosa**, on National
Highway 1 in Tagapo, is drawn on the map.

Jeepneys pick passengers up **by flag-down**, as in the thesis project (PASADA): they stop wherever
someone flags them, and drop them off where they are going. There are random passengers on the
street, and jeepneys come in with passengers already aboard. For now there are no other cars or
motorcycles.

## Run it

You need [SUMO](https://eclipse.dev/sumo/) (tested with 1.27.0) and Python 3. From this folder:

```bash
python run.py               # opens sumo-gui, press play
python run.py --nogui       # no window: prints the results at the end
```

- The simulation runs a whole day (0 to 86,400 s). Add `--end 3600` to stop after one hour.
- `--log` prints every flag-down, boarding and drop-off.
- `--traffic` also loads random cars and motorcycles (below).
- In sumo-gui, the passengers on the street are light blue and drawn larger, so you can see them. The jeepneys are yellow.
- Each run writes `output/`:
  - `tripinfo.xml`: every jeepney's trip, and every passenger's walks, wait and ride;
  - `stops.xml`: every jeepney stop;
  - `summary.json`: the numbers in the table;
  - `sumo.log`: SUMO's messages.
- Any other option goes to SUMO, for example `--seed 7`.

`sumo-gui -c jeepney.sumocfg` opens the roads with only the jeepneys, without passengers.

## The roads

| Road | Length | Where |
|---|---|---|
| National Highway 1 | 1.65 km | Through Tagapo, past SM City Santa Rosa |
| Rizal Boulevard | 1.79 km | From National Highway 1, just north of Tagapo, through Tagapo |

- Both directions of each road, with their lanes and sidewalks from OpenStreetMap.
  - National Highway 1 has two lanes each way.
  - Rizal Boulevard has one lane each way for most of its length (1.25 km), and two for the rest.
- Speed limits: 40 km/h on National Highway 1 and 30 km/h on Rizal Boulevard, unless OpenStreetMap says otherwise (RA 4136, JMC 2018-001).
- **200 m around Tagapo:** a road counts as inside when it is within 200 m of Tagapo. So each of the three road ends is 200 m past the boundary: National Highway 1 north, National Highway 1 south, and Rizal Boulevard. This takes in the junction where Rizal Boulevard leaves National Highway 1, 23 m north of Tagapo.
- Five traffic lights, all on National Highway 1. Every side street was removed, so four of them only stop traffic for a crosswalk, about 10 s every 90 s. The light where Rizal Boulevard meets National Highway 1 keeps its full cycle.
- **SM City Santa Rosa:** the mall's outline is drawn in blue in sumo-gui.
- Only these two roads have jeepney lines in Tagapo in the source data (below). Side streets are left out.

## The jeepneys

Six lines, each in both directions. Each line runs one jeepney every 5 minutes, all day.

| Line | Route | Length | Time (no passengers) |
|---|---|---|---|
| `N1_S`, `N1_N` | National Highway 1, past SM City Santa Rosa | 1.65 km | 3–3.5 min |
| `RIZ-FRS_S`, `RIZ-FRS_N`, `RIZ-N1_S`, `RIZ-N1_N` | National Highway 1 (250 m) and Rizal Boulevard | 2.04 km | about 5 min |

- The RIZ-FRS and RIZ-N1 lines only split outside the map, so here they drive the same route. They take turns, so a jeepney comes along Rizal Boulevard every 2.5 minutes each way.
- Vehicle type `jeepney` (the thesis's): 7 m long, 2.1 m wide, 22 seats, top speed 60 km/h, yellow.
- Jeepneys enter at one road end already moving, as if they came from outside, and leave at another.
- Each jeepney is its own `<vehicle>` in `demand/jeepneys.rou.xml`, so passengers can be aboard it when it comes in. To change how often they come, change `HEADWAY_S` in `tools/build_from_thesis.py` and build again (below).

## The passengers

All random, the same in every run (fixed seed), made by `tools/make_demand.py` as the thesis does.

**On the street:** 240 an hour on average (one every 15 s), all day: 5,745 in a day.

- Each appears at a random time, at a random point by one of the jeepney roads (their door).
- They walk along the sidewalk to the nearest roadside spot: 10 m in from either end of a piece of road, as if where their street meets the main road. There are 38 to 44 such spots along each line.
- They flag a jeepney there, or on the way if one comes while they walk beside its route.
- 70% are going somewhere inside the area, at least 300 m further along. They get off at the roadside spot nearest it and walk the rest.
- 30% are going out of the area. They stay on until the jeepney leaves the map.

**Riders:** every jeepney comes in with passengers already aboard, 11,668 in a day.

- Each of the 22 seats is taken with probability 0.5 × that hour's share of the peak (the thesis's day profile). So a jeepney comes in with about 11 riders at the peak (7:00–9:00 and 16:00–19:00) and with none or one at night.
- A rider gets off at a random roadside spot of the line, or (30%) rides on out of the area.

## How jeepneys stop: flag-down

`run.py` makes the jeepneys stop, with a simpler version of the thesis's flag-down controller
(`starosa_bayan/run.py`):

- A passenger at the roadside flags the nearest jeepney going their way that:
  - is within 200 m,
  - has a free seat (seats promised to other passengers count as taken),
  - and can still stop in time.
- A passenger still walking to the road flags one too, once they walk beside its route. The jeepney stops beside them and they stop walking.
- That jeepney gets two stops: beside the passenger, and where they get off. SUMO only lets a passenger on a jeepney that will stop where they are going (or leave the map there, for those going out of the area).
- A full jeepney drives past. If the flagged jeepney drives past anyway, or the passenger gets on another one, its stops are cancelled and they flag the next one.
- A rider's stop is booked when their jeepney comes in.
- Jeepneys stop nowhere else. A stop lasts at least 15 s (the thesis's), plus 2 s for each passenger getting on.
- Unlike the thesis's controller, a passenger takes any line going their way, not only one chosen line: the RIZ-FRS and RIZ-N1 lines share their route here. There is no event log beyond SUMO's outputs.

## Results

At the end of a run, `run.py` prints a table and writes it to `output/summary.json`:

- **Passengers on the street:** how many appeared, got off inside the area or rode out of it, and their mean walk to the road, wait (and the longest), ride, walk from the jeepney and door-to-door time.
- **Riders:** how many came in aboard, got off inside the area, or rode out.
- **Jeepneys:** trips and their mean time, stops and their mean length.
- **Flag-downs:** how many, how many while walking, and how often a flagged or full jeepney drove past.
- **Collisions, teleports and SUMO warnings.**

All of it is stand-in demand (240 passengers an hour and the thesis's rider levels), not a calibrated result.

## Other traffic (off for now)

There are no other cars or motorcycles unless you add `--traffic`. Then 120 vehicles an hour come
in at each of the three road ends (National Highway 1 north and south, and Rizal Boulevard), 360 an
hour in all, at random times. Each goes out at one of the other two road ends (`demand/traffic.rou.xml`).

- 70% are motorcycles and 30% cars, the share in the thesis's Balibago traffic count.
- They use the thesis's `car` and `motorcycle` types. Motorcycles can squeeze past jeepneys in the same lane (sublanes).
- They enter already moving, like the jeepneys.
- Not tested with the current passengers. In one earlier run with them, traffic seemed to jam after a collision at a junction, because stuck vehicles are never removed.

To change the number of passengers or vehicles, run for example
`python tools/make_demand.py --passengers 120 --vehicles 60` (both per hour).

## Files

| File | What it is |
|---|---|
| `run.py` | Runs the simulation, with the flag-down controller |
| `jeepney.sumocfg` | The roads and the jeepneys, one whole day, sublanes of 0.4 m |
| `network/tagapo.net.xml` | The roads |
| `network/barangays.poly.xml` | The outlines of Tagapo and SM City Santa Rosa, drawn in sumo-gui |
| `demand/jeepneys.rou.xml` | The jeepney type, the six routes and every jeepney of the day |
| `demand/jeepneys_loaded.rou.xml` | The same jeepneys, each with the riders it comes in with (what `run.py` loads) |
| `demand/passengers.rou.xml` | The passengers on the street |
| `demand/traffic.rou.xml` | The car and motorcycle types and their flows between the road ends (`--traffic` only) |
| `data/barangays.geojson` | Tagapo's boundary (longitude, latitude) |
| `tools/build_from_thesis.py` | How the roads and jeepneys were made (below) |
| `tools/make_demand.py` | How the passengers and other traffic were made (below) |

## How it was made

`tools/build_from_thesis.py` takes the SUMO network and jeepney lines of the PASADA thesis
project (its `starosa_bayan` folder). It keeps only the edges those lines drive, plus the other
direction of each road, and cuts them 200 m past Tagapo's boundary. It writes the roads, the
jeepneys and `jeepney.sumocfg`. It isn't needed to run the simulation. To make the files again,
with SUMO, `shapely` and `pyproj` installed:

```bash
python tools/build_from_thesis.py --thesis ../PASADA-abm-starosa-bayan/starosa_bayan
```

`tools/make_demand.py` then makes the passengers, the riders and the other traffic. It only needs
SUMO, and always gives the same files (the randomness has a fixed seed). Run it again after
`build_from_thesis.py`:

```bash
python tools/make_demand.py
```

## Sources

- Roads and the outline of SM City Santa Rosa (way 90546125): © OpenStreetMap contributors, ODbL. Downloaded 2026-10-16.
- Barangay boundaries: NAMRIA and PSA, via OCHA's COD-AB on HDX, CC BY-IGO 3.0. Valid on 2025-02-13.
- Jeepney routes: the PASADA thesis project's lines, from a group member who lives in the area.
