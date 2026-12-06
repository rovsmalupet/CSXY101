# Jeepney ABM: Tagapo

> What changed, why, and what is still open: see [PROGRESS.md](PROGRESS.md). AI assistants should read it first.

A small SUMO simulation of barangay **Tagapo**, Santa Rosa, Laguna. It has only the two roads
jeepneys run on there, **National Highway 1 and Rizal Boulevard**, each going on 200 m past Tagapo's
boundary, and the jeepneys driving them in both directions. **SM City Santa Rosa**, on National
Highway 1 in Tagapo, is drawn on the map.

Jeepneys pick passengers up **by flag-down**, as in the thesis project (PASADA): they stop wherever
someone flags them, and drop them off where they are going. There are random passengers on the
street, and jeepneys come in with passengers already aboard. The other traffic (cars, motorcycles,
buses and trucks) is what the group's videos of the two roads counted, hour by hour, as in the thesis.

## Run it

You need [SUMO](https://eclipse.dev/sumo/) (tested with 1.27.0) and Python 3. From this folder:

```bash
python run.py               # opens sumo-gui, press play
python run.py --nogui       # no window: prints the results at the end
```

- The simulation runs the morning rush, 07:00 to 10:00. The roads start empty and fill up in a few minutes. For the whole day: `--begin 0:00 --end 24:00`.
- `--begin 6:30` starts at another time; `--end 9:30` (or seconds, `--end 34200`) stops at another.
- `--log` prints every flag-down, boarding and drop-off.
- `--no-traffic` leaves out the other traffic (much faster).
- `--traffic-scale 1.5` runs with 1.5 times the other traffic (the stress scenario: `tools/scale_traffic.py` copies about half the vehicles into `demand/traffic_x1.5.rou.xml`; jeepneys and passengers stay the same). `tools/run_all.py --traffic-scale 1.5` puts those results in `results/0700-1000_traffic_x1.5/`.
- In sumo-gui, vehicles are drawn twice their size and passengers four times, so you can see them. Jeepneys are yellow, passengers light blue, motorcycles cyan, cars grey, buses blue and trucks brown.
- Each run writes `output/`:
  - `tripinfo.xml`: every vehicle's trip, and every passenger's walks, wait and ride;
  - `stops.xml`: every jeepney stop;
  - `counts.xml`: every vehicle passing where the cameras counted (below);
  - `summary.json`: the numbers in the table;
  - `sumo.log`: SUMO's messages.
- Any other option goes to SUMO, for example `--seed 7`.

`sumo-gui -c jeepney.sumocfg` opens the roads with only the jeepneys, without passengers.

## The roads

| Road | Length | Where |
|---|---|---|
| National Highway 1 | 1.61 km | Through Tagapo, past SM City Santa Rosa |
| Rizal Boulevard | 1.79 km | From National Highway 1, just north of Tagapo, through Tagapo |
| Six side roads at the traffic lights | about 200 m each | Biñan–Santa Rosa Access Road, Arcillas Boulevard, Metrogate Drive and three residential streets |

- Both directions of each road, with their lanes and sidewalks from OpenStreetMap.
  - National Highway 1 has two lanes each way.
  - Rizal Boulevard has one lane each way for most of its length (1.25 km), and two for the rest.
- Speed limits: 40 km/h on National Highway 1 and 30 km/h on Rizal Boulevard, unless OpenStreetMap says otherwise (RA 4136, JMC 2018-001).
- **200 m around Tagapo:** a road counts as inside when it is within 200 m of Tagapo. So each of the three road ends is 200 m past the boundary: National Highway 1 north, National Highway 1 south, and Rizal Boulevard. This takes in the junction where Rizal Boulevard leaves National Highway 1, 23 m north of Tagapo.
- Five traffic lights, all on National Highway 1, at the south end of Tagapo and where Rizal Boulevard leaves it.
  - **Side roads:** each road meeting National Highway 1 at a light goes on 200 m from the light, both directions, and is cut there (it follows its own street, without branches). There are six of them, at three lights, so those lights have phases for the side roads too. There is other traffic on them (below).
  - The light where Rizal Boulevard meets National Highway 1 has no other road. The light at SM City Santa Rosa's entrance is at a service road cars may not use, so it stops the highway for a crosswalk.
- **The four lights around SM City Santa Rosa** (within 400 m of it) are fixed-time, all with the same 60 s cycle (`network/signals.add.xml`):
  - The highway has 30 s of green (with the yellow), so the side roads wait 30 s at red.
  - Then the highway waits 30 s at red while the side roads, the turns off the highway and the crosswalks take their turns. At the five-road junction by Arcillas Boulevard its three side roads share those 30 s, so each gets a few seconds of green and waits about 50 s.
  - Not yet tested. In earlier tests a highway green only half the time (90 s / 90 s) carried about 1,600 of the 2,421 vehicles an hour the video counted northbound at 07:10, so a morning queue at the south entry may still build.
  - The four turn green for the highway together, so a car that gets through one is not stopped at the next (two of them are only 30 m apart).
- The light where Rizal Boulevard leaves the highway has no timing data, so, as in the thesis, it adjusts to traffic (vehicle-actuated): each green lasts as long as vehicles keep coming, from 5 s up to 90 s.
- **SM City Santa Rosa:** the mall's outline is drawn in blue in sumo-gui.
- Only National Highway 1 and Rizal Boulevard have jeepney lines in Tagapo in the source data (below). Other side streets are left out.

## The jeepneys

Six lines, each in both directions, all day: 4,032 jeepneys a day.

| Line | Route | Length | A jeepney every | Time (empty roads) |
|---|---|---|---|---|
| `N1_S`, `N1_N` | National Highway 1, past SM City Santa Rosa | 1.65 km | minute | 3–3.5 min |
| `RIZ-FRS_S`, `RIZ-FRS_N`, `RIZ-N1_S`, `RIZ-N1_N` | National Highway 1 (250 m) and Rizal Boulevard | 2.04 km | 5 minutes | about 5 min |

- As in the thesis: the National Highway 1 line every minute, because the Balibago videos saw 38 to 74 jeepneys an hour each way there. The Rizal Boulevard lines keep the thesis's stand-in, every 5 minutes, because the Tagapo videos missed most of their jeepneys.
- The RIZ-FRS and RIZ-N1 lines only split outside the map, so here they drive the same route. They take turns, so a jeepney comes along Rizal Boulevard every 2.5 minutes each way.
- Vehicle type `jeepney` (the thesis's): 7 m long, 2.1 m wide, 22 seats, top speed 60 km/h, yellow.
- Jeepneys enter at one road end already moving, as if they came from outside, and leave at another.
- Each jeepney is its own `<vehicle>` in `demand/jeepneys.rou.xml`, so passengers can be aboard it when it comes in. To change how often they come, change `HEADWAY_S` and `LINE_HEADWAY_S` in `tools/build_from_thesis.py` and build again (below).

## The passengers

All random, the same in every run (fixed seed), made by `tools/make_demand.py`. Where they live and
where they go are the thesis's data:

- **Homes:** Meta's 2020 population grid (people per ~30 m cell), the 2,377 cells inside Tagapo: 48,283 people (`data/population.csv`).
- **Activity locations:** the thesis's OpenStreetMap places inside Tagapo, 232 of them: 114 shops, 50 food, 26 recreation, 10 workplaces, 10 services, 6 healthcare, 5 schools, 5 markets, 2 malls, 2 terminals and 2 places of worship (`data/activity_locations.csv`).
- The map only has the jeepney roads, so each home and each place belongs to its nearest jeepney road (National Highway 1 or Rizal Boulevard), both directions. People live 365 m from it on average; 28% over 500 m (Tagapo's west side). The places are 127 m from it on average.

**On the street:** 30% of Tagapo's 48,283 people (Meta 2020) in a day, so about 600 an hour (one every 6 s), all day (`POPULATION_SHARE` in `tools/make_demand.py`).

- Each appears at a random time. Their home is a random cell of the grid, drawn by its people, so busier cells send more passengers. They appear by the jeepney road nearest their home, on the side going their way (their door).
- They walk along the sidewalk to the nearest roadside spot: 10 m in from either end of a piece of road, as if where their street meets the main road. There are 38 to 44 such spots along each line.
- A jeepney only stops where its curb lane leads on along its route. Just before the Rizal Boulevard turn, only the inner lane turns, so the Rizal lines don't stop there: a jeepney that stopped at the curb there stood at the end of its lane for minutes, waiting to change lanes, with every jeepney behind it.
- They flag a jeepney there, or on the way if one comes while they walk beside its route.
- 50% go to a random activity location by their road, at least 300 m further along. They get off at the roadside spot nearest it and walk the rest.
- 50% go to the end of the area or out of it, either way along their road. They stay on until the jeepney leaves the map.

**Riders:** every jeepney comes in 60–100% full: 14 to 22 of its 22 seats, drawn evenly, all day. That is 72,799 riders in a day, 18 a jeepney.

- 50% go to a random activity location by the jeepney's road: they get off at the roadside spot nearest it and walk the rest.
- 50% ride on through and out of the area.

Each passenger and rider has a `<param key="destination">` (the location's id and category, or `out`), and each passenger a `<param key="home">` (the cell's longitude and latitude), so another model can use the same people.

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

## How jeepneys stop: designated stops (`--spacing`)

```bash
python run.py --spacing 300           # designated stops every 300 m instead of flag-down
```

The other behaviour to compare with flag-down. Jeepneys stop only at designated stops, and only when
someone is waiting there or getting off there (otherwise they drive past the stop).

- **The stops** (`tools/make_stops.py`): on each route, one every *spacing* metres, spread evenly over
  the stretch where a jeepney can stop (the same rules as flag-down: not in a route's first or last piece
  of road, not within 10 m of a junction, not before the Rizal Boulevard turn). A route shorter than the
  spacing gets one stop, in its middle. Lines on the same roads share their stops. They are drawn in sumo-gui.
- **The same people** as flag-down (same homes, destinations and times). Only where they get on and off changes:
  - going out of the area: they walk to the stop nearest their door,
  - going to a place in Tagapo: they take the two stops (on, then off further along) with the shortest walk
    in all. If there is no such pair, or walking straight there is no longer, they walk the whole way,
  - riders get off at the stop nearest where they go and walk the rest.
- Passengers flag a jeepney only once they are at their stop, not while walking. The rest is the same
  flag-down controller: nearest jeepney within 200 m with a free seat, 15 s per stop plus 2 s per passenger.
- `run.py --spacing N` makes the files the first time (`demand/stops_N/`), or run `python tools/make_stops.py --spacing N`.

## Results

At the end of a run, `run.py` prints a table and writes it to `output/summary.json`:

- **Passengers on the street:** how many appeared, got off inside the area or rode out of it, and their mean walk to the road, wait (and the longest), ride, walk from the jeepney and door-to-door time.
- **Riders:** how many came in aboard, got off inside the area, or rode out.
- **Jeepneys:** trips and their mean time, stops and their mean length.
- **Flag-downs:** how many, how many while walking, and how often a flagged or full jeepney drove past.
- **Collisions, teleports and SUMO warnings.**

The number of passengers (30% of the population a day) and the riders' load (60–100%) are stand-ins, not counted, so these are not calibrated results.

## Seeds: the same result every run

Two seeds, both **42**:

| Seed | Where | What it picks |
|---|---|---|
| Demand | `python tools/make_demand.py --seed 42` (the default) | Each passenger's time, door, destination and line; the riders aboard each jeepney; the other traffic's departure times (seed `"42-traffic"`) |
| SUMO | `<seed value="42"/>` in `jeepney.sumocfg`, or `python run.py --seed 42` | Each driver's speed and small driving errors |

With the same seeds, the same files and the same SUMO version (1.27.0), every run gives exactly the
same trips, stops and counts. (Checked: two 2-hour runs with all the traffic gave identical
`tripinfo.xml`, `stops.xml` and `counts.xml`; only the clock times in the file headers differ.)

To compare against another model (for example jeepneys with fixed stops), give it the same demand
files (`demand/passengers.rou.xml`, `demand/jeepneys_loaded.rou.xml`, `demand/traffic.rou.xml`) rather than
only the same seed number. Another program draws its random numbers in another order, so the same
seed there gives different passengers.

For repeat runs, agree on a list of seeds (for example 42 to 51), run both models with each, and
compare the averages: `python run.py --seed N` for new drivers, and also `python tools/make_demand.py --seed N`
for new passengers (share those files too). `output/` is overwritten by each run, so copy it away between runs.

## Other traffic: from the videos

The group filmed both roads (as in the thesis's `data/traffic_counts/`), and the thesis's counting
pipeline counted every vehicle crossing a line across the road, by type and direction:

| Camera | Road | Videos | Where |
|---|---|---|---|
| Balibago N1 | National Highway 1 | 07:10, 11:27 and 14:10, half an hour each (2026-11-12, 13 and 23) | 2 km south of the map: its counts stand for National Highway 1 here |
| Tagapo Rizal | Rizal Boulevard | 07:27, 08:02, 11:24 and 14:22, 10 to 22 minutes each (2026-11-17) | On the map, in Tagapo |

`tools/make_demand.py` turns them into traffic as the thesis does (`make_background.py`):

- On each road, each way, vehicles of each type (car, motorcycle, bus, truck) at the rate the videos counted:
  - in a video's hour, its rate (the mean of the two Tagapo morning clips);
  - between two videos' hours, in between, drawn straight;
  - before the first video and after the last, that video's rate times the thesis's day profile (the hour's share of the peak), so the night is quiet.
- The camera counts a jeepney as a car, bus or truck, so our own jeepneys passing it (60 an hour each way on National Highway 1, 24 on Rizal Boulevard) are taken off its buses and trucks.
- The Tagapo videos don't tell the two directions apart, so each way gets half of what they counted.
- Each vehicle drives the whole road through the map along the jeepney route, coming in already moving. Rizal Boulevard's traffic stays on Rizal Boulevard, as in the thesis.
- The vehicles of each hour are spread evenly over it.
- The thesis's vehicle types: cars and motorcycles (which squeeze past other vehicles in the same lane, with sublanes), buses and trucks.

**Side roads at the traffic lights:** no camera filmed them, so their traffic is a stand-in, as the
thesis's traffic off the counted roads is (`SIDE_PER_HOUR` in `tools/make_demand.py`):

- At the peak, 300 vehicles an hour come in from each secondary road (Biñan–Santa Rosa Access Road, Arcillas Boulevard: 150 cars and 150 motorcycles, half the thesis's figure for the Tagaytay Road; the whole figure jammed the highway) and 100 from each residential street, and as many go out. Other hours follow the day's profile.
- Each goes to an end of National Highway 1 or to another side road (across the highway, or along it to another light), picked as the thesis picks where gateway traffic goes: in proportion to how much leaves there (an end of the highway counts as 1,800 an hour).
- Those going out on a side road come from the other side roads, and the rest from the ends of National Highway 1.
- Side-road traffic that passes the Balibago camera's spot is taken off that camera's counted traffic, so the camera still counts what the videos did. The extra traffic is at the lights and on the highway north of them.

That is 94,291 vehicles a day (58,880 motorcycles, 28,983 cars, 4,682 trucks and 1,746 buses), 26,874
of them to or from the side roads, the most at 17:00. `--no-traffic` leaves them all out.

**Check against the videos:** the simulation counts every vehicle passing where each camera counted
(Balibago's at the south end of National Highway 1, the nearest point of the map). At the end of a run,
`run.py` sets its counts beside each video the run covered, in vehicles an hour per direction and
class (car, motorcycle, and "large": the camera's buses and trucks against our jeepneys, buses and
trucks), with the GEH statistic. GEH under 5 is a good match; the thesis aims for 85% of the cells.

## Files

| File | What it is |
|---|---|
| `run.py` | Runs the simulation, with the flag-down controller (or designated stops, `--spacing`) |
| `jeepney.sumocfg` | The roads, traffic lights and jeepneys, one whole day, sublanes of 0.4 m |
| `network/tagapo.net.xml` | The roads |
| `network/signals.add.xml` | The traffic lights: fixed-time around SM (30 s red, 30 s green), else vehicle-actuated |
| `network/barangays.poly.xml` | The outlines of Tagapo and SM City Santa Rosa, drawn in sumo-gui |
| `demand/jeepneys.rou.xml` | The jeepney type, the six routes and every jeepney of the day |
| `demand/jeepneys_loaded.rou.xml` | The same jeepneys, each with the riders it comes in with (what `run.py` loads) |
| `demand/passengers.rou.xml` | The passengers on the street |
| `demand/traffic.rou.xml` | The other traffic: from the videos' counts, and on the side roads |
| `data/traffic_counts.csv` | The videos' counts: vehicles an hour by camera, video, direction and type |
| `data/population.csv` | Meta's population grid in Tagapo: people per ~30 m cell (where passengers live) |
| `data/activity_locations.csv` | The activity locations in Tagapo (where passengers go) |
| `data/barangays.geojson` | Tagapo's boundary (longitude, latitude) |
| `tools/build_from_thesis.py` | How the roads and jeepneys were made (below) |
| `tools/make_demand.py` | How the passengers and the other traffic were made (below) |
| `tools/make_stops.py` | The designated stops for `--spacing`, and the same passengers and riders using them (`demand/stops_N/`) |

## How it was made

`tools/build_from_thesis.py` takes the SUMO network and jeepney lines of the PASADA thesis
project (its `starosa_bayan` folder). It keeps only the edges those lines drive, plus the other
direction of each road, and cuts them 200 m past Tagapo's boundary. It writes the roads, the
traffic lights, the jeepneys, `jeepney.sumocfg`, the videos' counts from the thesis's
`data/traffic_counts/`, and Tagapo's part of the thesis's population grid
(`../population_extraction/output/`) and activity locations (`data/locations_9_barangays.csv`). It isn't needed to run the simulation. To make the files again,
with SUMO, `shapely` and `pyproj` installed:

```bash
python tools/build_from_thesis.py --thesis ../PASADA-abm-starosa-bayan/starosa_bayan
```

`tools/make_demand.py` then makes the passengers and the riders (from `data/population.csv` and
`data/activity_locations.csv`) and the other traffic (from `data/traffic_counts.csv`). It only needs SUMO, and always gives the same files (the randomness has a fixed seed). Run it again after
`build_from_thesis.py`:

```bash
python tools/make_demand.py
```

## Sources

- Roads and the outline of SM City Santa Rosa (way 90546125): © OpenStreetMap contributors, ODbL. Downloaded 2026-10-16.
- Barangay boundaries: NAMRIA and PSA, via OCHA's COD-AB on HDX, CC BY-IGO 3.0. Valid on 2025-02-13.
- Jeepney routes: the PASADA thesis project's lines, from a group member who lives in the area.
- Population: Meta's high resolution population density maps, Philippines, 2020 (`phl_general_2020`), on HDX, CC BY. Estimates per ~30 m cell, not a census; cut to Santa Rosa by the thesis's `population_extraction`.
- Activity locations: © OpenStreetMap contributors, ODbL (data of 2026-10-16), sorted into categories by the thesis (`sumo_track`).
- Traffic counts: the PASADA group's videos of National Highway 1 in Balibago (2026-11-12, 13 and 23) and Rizal Boulevard in Tagapo (2026-11-17), counted by the group's counting pipeline. Its jeepney labels are unchecked model guesses, and the camera clocks are not checked against a clock.
