# Results

Simulation only, 2026-12-22. Each terrain is generated from its seed; seeds 201-203 were not
used while developing or tuning. Raw numbers are in [results/](results/).

"p95" is the horizontal error that 95 % of fixes stay within. "Claimed" is the share of fixes
inside the 95 % circle the filter itself reports; it should be about 95 % or more.

## Full flights: 30 minutes, 37-38 km flown, up to 10.7 km from the start

| Flight | Rate | Median | p95 | Worst | Within 10 m | Claimed |
|---|---|---|---|---|---|---|
| 201 | 10 Hz | 0.9 m | **2.9 m** | 5.2 m | 100 % | 98 % |
| 202 | 10 Hz | 0.8 m | **2.9 m** | 10.6 m | 99.96 % | 98 % |
| 203 | 10 Hz | 0.8 m | **2.0 m** | 8.7 m | 100 % | 99.7 % |

```bash
uv run gpsdenied evaluate --seeds 201 202 203 --duration 1800
```

## The same flights with a much poorer map (`--map-difference 2`)

Detail is added to the night scene that the map does not have, four times the default. About
half the map matches are then refused as too weak.

| Flight | Median | p95 | Worst | Within 10 m | Claimed |
|---|---|---|---|---|---|
| 201 | 1.5 m | **4.1 m** | 9.6 m | 100 % | 98 % |
| 202 | 1.6 m | **5.2 m** | 16.9 m | 98.0 % | 95 % |
| 203 | 1.1 m | **3.4 m** | 18.7 m | 99.7 % | 98.5 % |

## Camera sees nothing for 60 s (`--duration 300 --blind 120 60`), as in thick fog

Fixes keep coming at 10 Hz on inertial sensing and the altimeter. The worst error reached
**27 m, 15 m and 23 m**, so 10 m is not held through a one-minute blackout.

## A poorer accelerometer (`--duration 300 --accel-bias 0.1`)

About 10 mg of bias instead of 3 mg. p95 was **14.0 m, 7.1 m and 3.0 m**: one flight in three
fails. The filter is also overconfident here (2 % and 28 % inside its claimed circle on two
flights), because it is set up for the better part. Buy a sensor with 3 mg or less in-run
bias, or set the filter to match the part.

## Computing time

About 38 times faster than real time on one core of an Intel laptop with other work running;
99 % of thermal frames took under 13 ms. **Not yet measured on a Jetson.**

## What the simulation leaves out

- **The map comes from the same generator as the scene.** A real thermal survey differs in
  ways not modelled, and a daytime satellite image looks different altogether.
- The elevation model is exact. Real ones are metres off and miss trees and buildings.
- Buildings and trees have no height, so there is no parallax or occlusion.
- The camera is perfectly calibrated, aligned and synchronised with the IMU; frames have no
  motion blur, rolling readout or shutter pauses.
- Vibration, gyro scale error and temperature drift are not modelled.
- Flights cover 15-25 m/s and about 220-480 m above ground. Take-off, landing and low flight
  are not covered.
- The start position is known to about 5 m.

## What was learned on the way

- Phase correlation between frames locks onto the camera's fixed-pattern noise and reports no
  motion. Normalised correlation does not.
- Slow temperature gradients make every place look alike. Removing them from both images cut
  wrong matches from 22 of 84 to 2 of 84 on the hardest development terrain.
- Trusting the vehicle's attitude sensor (1 deg in motion) failed a development flight at
  440 m. The filter now integrates the gyros itself.
- The altimeter against the elevation model gives a rough position alone: a 60 m start error
  fell to about 13 m in a minute without any map match.

## Real thermal pictures against visible ones (2026-12-22)

394 DroneVehicle pairs, 193 with a bright visible picture (day) and 201 dark (night). A random crop of the thermal picture is searched for in the whole visible picture. `current` is the high-pass correlation the estimator uses, `edges` correlates edge strength, `xfeat` is a learned matcher (Apache-2.0).

| Crop | Light | Method | Within 10 px | Within 25 px |
|---|---|---|---|---|
| 192 px | day | current | 56% | 68% |
| 192 px | day | edges | 69% | 77% |
| 192 px | day | xfeat | 64% | 74% |
| 192 px | night | current | 27% | 38% |
| 192 px | night | edges | 58% | 68% |
| 192 px | night | xfeat | 32% | 41% |
| 384 px | day | current | 70% | 82% |
| 384 px | day | edges | 89% | 99% |
| 384 px | day | xfeat | 91% | 100% |
| 384 px | night | current | 45% | 65% |
| 384 px | night | edges | 92% | 98% |
| 384 px | night | xfeat | 77% | 86% |

What this does and does not show:

- Errors are in pixels. The pairs have no map positions, so this says nothing about metres.
- It is easier than a satellite map: same moment, same drone, same viewpoint.
- Most day pairs (142 pictures) come from one road site, so the day figures rest on little variety.
- The dark visible pictures are not map-like; a satellite map is taken in daylight. No pair here is night thermal against a daylight picture, which is the case that matters.
- The estimator still uses `current`. Nothing in the flight results above has changed.

Run with `scripts/pairs_benchmark.py`; the pictures are not in this repository because the publisher states no licence.
