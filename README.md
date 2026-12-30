# GPSDenied: finding a drone's position at night, without GPS

[![ci](https://github.com/veerendra-saraswathi/GPSDenied/actions/workflows/ci.yml/badge.svg)](https://github.com/veerendra-saraswathi/GPSDenied/actions/workflows/ci.yml)

## Problem statement

Develop technology that can localize a UAV in GPS-denied environments during night-time
operations. The sensors must work at night. The algorithm must run on an edge device and
be demonstrated on a UAV in real time. One sensor or several may be used, and motion
compensation is allowed.

**Flight conditions**

| Parameter | Value |
|---|---|
| Speed | up to 25 m/s |
| Altitude | up to 500 m |
| Range | more than 10 km |
| Sensor weight | at most 500 g |
| Flight duration | 30 minutes |
| Terrain | ground terrain |
| Computer | NVIDIA Jetson Orin NX, or equivalent that meets the performance below |

**Specifications**

| | |
|---|---|
| Input | data from sensors that work at night |
| Output | the vehicle's coordinates (latitude, longitude) |
| Accuracy | 10 m or better |
| Update rate | 10 Hz |

**Scope of work:** collect sensor data from a UAV platform; implement the localization
algorithms; test them in simulation and in the field; document them.

**Deliverables:** data files; software and source code; test suite; the selected sensor.

**Timeline:** 9-12 months.

## Who it is for

Civilian drone operators who lose satellite positioning when they need it most: night
search and rescue in deep river valleys after floods and landslides, wildfire crews flying
in smoke, and night flights over farmland to spot wild animals before they reach crops.

The software computes a position and hands it to the vehicle's own autopilot and pilot. It
never commands the vehicle. It does not track people, and it does not jam or spoof anything.

Tunnels, mines, building interiors and the underside of bridges need a different method:
there is no map to look down on. They are outside this version.

## How it works

```
thermal camera ──> level and scale the frame ──┬─> compare with a recent frame ──> motion ──┐
                   (motion compensation)       └─> find it on a thermal map ──> position ──┤
IMU ───────────────────────────────────────────────────────────> motion between frames ────┼─> Kalman ─> lat, lon
laser altimeter + elevation model ───────────────────> height, and a rough position ───────┤   filter    at 10 Hz
barometer ─────────────────────────────────────────────────────> height ───────────────────┘
```

Inertial sensing and frame-to-frame motion drift without limit. Matching each frame to a
georeferenced map removes the drift, so the map match is what makes 10 m possible. Every fix
carries the uncertainty the filter claims and the time since the last map match, so the
autopilot can tell a good fix from a guess.

The sensor set, weights and open questions are in the
[sensor trade study](docs/sensor-trade-study.md): about 236 g of the 500 g allowed.

## Results so far

| 30-minute simulated night flights, terrain not used in tuning | 95 % of fixes within | Worst error | Rate |
|---|---|---|---|
| Three flights, 10.7 km from the start | 2.0-2.9 m | 5-11 m | 10 Hz |
| Same flights, much poorer map | 3.4-5.2 m | 10-19 m | 10 Hz |
| Required | 10 m | | 10 Hz |

If the camera sees nothing for 60 seconds, the error grows to 15-27 m.

Full tables, stress tests and what the simulation leaves out: [docs/results.md](docs/results.md).

**On real night images the target is not met yet.** Flown over real thermal ground (desert, stitched
from a public data set) with a real satellite map, 95 % of fixes were within 9 to 15 m over 30 minutes, and
13 to 18 m with the settings chosen beforehand. That uses a published trained matcher; the correlation used
in the table above fails there. Motion and sensor errors were still simulated, and part of the error is the
data set's own maps being out of line with each other, so it cannot settle a 10 m requirement.

The filter now allows for a map that is out by a few metres, so the error it claims is closer to the error it
has. In three further flights the claimed 95 % circle held 83, 90 and 100 % of the time, against 18 to 69 %
before. The aim is 95 % on every flight, so this is not finished either.

**It runs live on a laptop.** Played at flight speed for 30 minutes over the real night images, it sent all 18,001
positions at 10 Hz, 3 of them late by up to 16 ms, with 95 % within 7.6 m on the ground where it does best.

**A small Jetson keeps up.** An 8 GB Orin Nano Super, not yet the Orin NX above, held 10 Hz for a 10-minute flight
with no position late, on about 5 W, and computes 3 times faster than real time. On that flight 95 % were within
10.5 m, just over the 10 m needed; a laptop gives the same error. 30 minutes on the board and real sensors are
still to come ([results](docs/results.md)).

## Run it

Needs [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

```bash
uv run pytest -q
```

```bash
uv run gpsdenied evaluate --seeds 1 2 3 --duration 180
```

```bash
uv run gpsdenied simulate data/flight.npz --duration 120
```

```bash
uv run gpsdenied run data/flight.npz --out data/fixes.csv
```

### Live

Plays a flight at the speed it was flown, as if the sensors were attached, and sends each position out as a UDP
datagram (JSON, `127.0.0.1:47810` unless `--to` says otherwise) the moment it is computed:

```bash
uv run gpsdenied live data/flight.npz
```

`scripts/live_flight.py` does the same over the real night images with the trained matcher. A match takes most of a
second, so it runs in the background: positions keep coming ten times a second, and a late match still corrects the
moment its picture was taken. The images are not part of this repository.

| Path | What it does |
|---|---|
| `estimator.py` | the `Estimator` interface and the Kalman filter |
| `correlate.py` | image matching |
| `camera.py` | camera model; levelling and scaling a frame |
| `maps.py`, `geo.py` | map tiles; latitude/longitude to metres |
| `events.py`, `dataset.py` | sensor samples; the flight file (`.npz`), simulated or recorded |
| `synthetic.py`, `trajectory.py`, `simulate.py` | terrain, night scene, flight path, sensor errors |
| `live.py` | runs against the clock and sends the fixes out |
| `recording.py` | records every sensor to one file, and reads it back |
| `lens.py` | a wide lens that bends the picture: finding its bend, and making pictures straight |
| `bench.py` | finds each sensor's delay and the camera's angle: [bench procedure](docs/bench.md) |
| `evaluate.py`, `cli.py` | scoring against 10 m at 10 Hz |

## How it is judged

The specification gives no percentile for "10 m or better". This project reads it as **95 %
of fixes within 10 m horizontally**, delivered at 10 Hz, computed faster than real time, and
also reports the worst error. Confirm this reading with the customer. Field flights will be
scored the same way against an RTK GNSS receiver that the estimator never sees.

## Milestones

| | Months | Work | Done when |
|---|---|---|---|
| M0 | 0 | Design, simulator, estimator, tests | this repository |
| M1 | 1-2 | Match public night thermal data to satellite maps | the match error on real images is known |
| M2 | 2-4 | Buy sensors, build the payload, first recording flights with RTK truth | a recorded night flight runs through `gpsdenied run` |
| M3 | 4-6 | Improve matching on own data; add a learned matcher if M1 or M2 needs it | p95 within 10 m on recorded flights |
| M4 | 6-8 | Port to the Jetson Orin NX; live sensor drivers | 10 Hz on the Jetson with margin, sensors attached |
| M5 | 8-10 | Night flight tests: 25 m/s, up to 500 m, over 10 km, 30 minutes | p95 within 10 m, live, on the vehicle |
| M6 | 10-12 | Documentation, data files, handover | all deliverables accepted |

The plan for own night data, with its pass marks, is in [docs/night-flight-plan.md](docs/night-flight-plan.md).

Test flights need the airspace permissions for night and long-range flying, and a safety
pilot with a working GNSS receiver.
