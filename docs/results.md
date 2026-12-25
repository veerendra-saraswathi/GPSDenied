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
99 % of thermal frames took under 13 ms. The Jetson is measured in the last section.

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

## Real night thermal against a real satellite map (2026-12-22)

Boson-nighttime test split (Xiao et al., RA-L 2024): thermal pictures of 512 x 512 m of desert, matched one at a time to a daytime Bing satellite image from a position that is wrong by up to 128 m or 512 m on each axis. 940 and 936 pictures evenly spaced through the split, the same ones for every method. This is matching alone: no filter, no motion.

| Start wrong by up to | Method | Median error | 95 % within | Within 10 m | Within 25 m |
|---|---|---|---|---|---|
| 128 m | current-192m | 191.1 m | 398 m | 4% | 15% |
| 128 m | current-512m | 26.0 m | 187 m | 8% | 47% |
| 128 m | edges-192m | 224.3 m | 402 m | 6% | 10% |
| 128 m | edges-512m | 15.8 m | 226 m | 30% | 57% |
| 128 m | sthn-one-stage | 9.1 m | 20 m | 57% | 98% |
| 128 m | sthn-two-stages | 6.0 m | 15 m | 79% | 100% |
| 128 m | xfeat | 621.1 m | 859 m | 6% | 13% |
| 512 m | current-192m | 559.7 m | 1113 m | 3% | 9% |
| 512 m | current-512m | 29.9 m | 799 m | 7% | 39% |
| 512 m | edges-192m | 593.8 m | 1132 m | 5% | 7% |
| 512 m | edges-512m | 256.2 m | 922 m | 23% | 38% |
| 512 m | sthn-one-stage | 12.7 m | 339 m | 37% | 78% |
| 512 m | sthn-two-stages | 6.5 m | 245 m | 72% | 91% |
| 512 m | xfeat | 636.1 m | 1132 m | 7% | 17% |

`current` is what the estimator uses, `edges` correlates edge strength; 192m and 512m are the ground covered. `sthn` is the dataset authors' trained matcher, `xfeat` a general learned matcher.

What this shows:

- **The estimator's present matching does not work on this terrain.** Its simulated flight results do not carry over to a real map like this one.
- The two-stage trained matcher does work from 128 m. From 512 m it is right about nine times in ten; rejecting matches whose scale comes out wrong removed nearly all the rest, with the cut-off chosen on these same pictures.
- Edge matching, best on the drone pairs above, is far from enough here.
- Covering more ground matters: every correlation method is much worse at 192 m than at 512 m.

What it does not show:

- STHN was trained on neighbouring ground from the same flights, camera and nights. Expect worse somewhere new; how much worse is not measured.
- The pictures are cut from stitched, levelled thermal maps, not raw frames. Heading and scale are already right.
- "Truth" is only as good as that stitching, so part of the last few metres may be the reference, not the matcher.
- One area and one kind of terrain. XFeat was given a wider map than the 128 m correlation searches.
- STHN takes 63 ms a match on an RTX 4090. On a Jetson Orin Nano Super it takes 260 ms (last section).

Run with `python -m gpsdenied.realdata` and `scripts/boson_learned.py`. The images are not in this repository.

## Flights over real thermal ground (2026-12-22): not yet within 10 m

`scripts/boson_flights.py` stitches the pictures of one real flight back into one landscape and flies the simulator over it for 30 minutes. The thermal ground and the satellite map are real. The motion, the sensor errors and the camera noise are simulated, and the ground is taken as flat. The filter takes one match a second from the two-stage trained matcher.

Settings were chosen on the validation grounds and committed (c9de3c9) before these flights. Figures are the error that 95 % of the 10 Hz fixes stay under; the target is 10 m.

| Ground | Seed | Trained matcher | with lean removed | Old matching | No map | Worst (trained) | Within 10 m (trained) | Within claimed 95 % (trained) |
|---|---|---|---|---|---|---|---|---|
| test0 | 201 | 14.6 m | 17.6 m | 429.0 m | 1032.7 m | 19 m | 53% | 24% |
| test0 | 202 | 14.4 m | 17.5 m | 297.7 m | 123.6 m | 16 m | 50% | 18% |
| test1 | 201 | 12.8 m | 16.5 m | 101.0 m | 467.0 m | 21 m | 81% | 33% |
| test1 | 202 | 11.7 m | 14.5 m | 62.8 m | 262.3 m | 14 m | 84% | 35% |
| test2 | 201 | 12.2 m | 15.9 m | 181.2 m | 355.0 m | 15 m | 90% | 56% |
| test2 | 202 | 9.1 m | 12.9 m | 60.6 m | 198.4 m | 12 m | 97% | 69% |

- **The configuration chosen beforehand ("with lean removed") fails all six flights.** Without the lean correction, one of six passes.
- The trained matcher keeps the error bounded for 30 minutes and over 6 km from the start. Without the map it grows to between 120 m and 1 km.
- The filter is too sure of itself: far fewer than 95 % of fixes lie inside the circle it claims.

Why the correction failed: on the validation grounds the matcher put positions 4 m too far west, and that was removed as a property of the matcher. On the test grounds they come out too far east instead.

Part of this is the reference, not the matcher. Edge correlation, which shares nothing with the trained matcher, shows the same shift from west to east across the first test ground:

| Columns of the map | 1500 | 3100 | 4700 | 6300 | 7900 |
|---|---|---|---|---|---|
| Trained matcher, metres east | 11.3 | 12.0 | 9.2 | 2.2 | 0.1 |
| Edge correlation, metres east | 12.2 | 12.0 | 10.0 | 3.8 | -2.3 |

So the stitched thermal map and the satellite image are out of line with each other by up to about 12 m there. The agreement is weaker on the other two test grounds, and there is none north to south. This was looked into after the scores were known, and no score has been adjusted for it. It means this data set cannot settle a 10 m requirement by itself: that needs ground truth from a survey-grade GPS log.

Two things learned about the matcher on the validation grounds:

- It does not sense rotation. Pictures turned by 8 degrees are reported as turned by 0.1. Feeding that back as a heading measurement locked heading errors in, so the filter now takes position only. Position stays good to about 5 degrees of turn.
- It needs 512 m of ground in view, so these flights use a 75 degree lens at 380 to 480 m. Lower flight needs another matcher.

Over all 24,972 test pictures far enough from the edge of the map (start wrong by up to 128 m), the matcher alone has a median error of 6.0 m, 78.5 % within 10 m and 99.7 % within 25 m.

## An honest claimed error (2026-12-22): much better, still short on two of three grounds

The filter above was too sure of itself because a map that is out of line by a few metres makes every match wrong in the same direction, and the filter took them for independent. It now carries the map's shift as two more states. Nothing on board can tell the shift from the position, so the purpose is an honest claim, not a smaller error.

On the validation grounds the matcher's error was measured every 80 m (`scripts/match_errors.py grid`). It is mostly a steady shift: 3 to 6 m on average, hardly changing over a kilometre. Six 15-minute flights over those grounds, with the measured errors standing in for the matcher, compared how much shift to allow for on each axis:

| Shift allowed | Changing over | Typical claim (95 % radius) | Claim held, worst flight | Best flight |
|---|---|---|---|---|
| 0 m |  | 5.3-5.6 m | 18% | 93% |
| 3 m | 1 km | 7.8-7.9 m | 59% | 100% |
| 3 m | 5 km | 8.5-8.7 m | 84% | 100% |
| 5 m | 1 km | 10.2-10.3 m | 81% | 100% |
| 5 m | 5 km | 11.7-11.9 m | 99% | 100% |
| 7 m | 1 km | 12.3-12.6 m | 95% | 100% |
| 7 m | 5 km | 14.5-14.7 m | 100% | 100% |

The rule, set before looking: the smallest allowance whose claim holds at least 95 % of the time on every flight. That is 5 m over 5 km, committed (b7a2698) before the flights below.

One 30-minute flight over each test ground, a new seed, the trained matcher itself:

| Ground | Seed | 95 % of fixes within | Worst | Within 10 m | Within claimed 95 % | Before, other seeds: 95 % within, claim held |
|---|---|---|---|---|---|---|
| test0 | 301 | 14.2 m | 16 m | 66% | 83% | 14.4-14.6 m, 18-24% |
| test1 | 301 | 7.7 m | 14 m | 99% | 100% | 11.7-12.8 m, 33-35% |
| test2 | 301 | 15.5 m | 20 m | 83% | 90% | 9.1-12.2 m, 56-69% |

- **The claim holds on one ground of three.** On the other two it holds less often than the 95 % it promises, though far more often than before.
- The likely reason is a map further out of line than the practice grounds showed: on test0 the two maps differ by up to about 12 m. The allowance has not been raised to make these flights pass.
- The test grounds had been looked at before, in the section above, so this is not a first look at unseen ground. Only the flights are new.
- The one like-for-like comparison is a 10-minute flight over test1 (seed 1), flown twice with only the allowance changed: the claim held 54 % of the time without it and 100 % with it, and 95 % of fixes were within 10.8 m and 8.3 m.
- One flight a ground, so the change in the 95 % error is not evidence of better accuracy.
- **All three count as failed.** Two exceed 10 m. The third, on test1, is within 10 m but was computed slower than real time (0.76 x), on a laptop processor without a GPU running two flights at once. Timing on a Jetson came later: see the last section.
- For use elsewhere the allowance is a property of the map, and has to be measured for each map source against surveyed points.

## Live, against the clock (2026-12-23): 10 Hz held for 30 minutes on a laptop

The same flight as test1, seed 301 above, but played at the speed it was flown: each sensor sample is handed over when it is due and not before, and each fix is sent out over UDP as soon as it is computed (`scripts/live_flight.py`). The trained matcher runs in the background, and its answer corrects the moment the picture was taken.

| | Live | Offline, the filter waiting for each match |
|---|---|---|
| Fixes | 18 001, 10 a second | 18 001 |
| From the time a fix is for to its sending | 3 ms typical, 7 ms for 99 %, 116 ms at worst | does not apply |
| Late: not out before the next was due | 3 of 18 001 | does not apply |
| 95 % of fixes within | 7.6 m | 7.7 m |
| Worst | 14.8 m | 14.3 m |
| Within claimed 95 % | 99.9% | 100% |
| Matches used | 1 245 | 1 778 |
| Age of a match when used | 1.0 s typical, 2.4 s for 95 %, 3.7 s at worst | none |

- Without the background matcher this could not have been live: a match took longer than the time between two pictures, and the whole flight ran at 0.76 of real time.
- Fewer matches, each a second or more old, cost no accuracy on this flight. It is one flight on the ground where the offline filter did best; test0 and test2 miss 10 m offline and have not been flown live.
- The laptop (6-core Intel, no GPU used) was not kept free: the 3D view was open for part of the flight, and screen recordings ran. That may explain the late fixes and the old matches; it was not looked into.
- The sensors were simulated and came from a file in the same program, so sensor drivers and their delays are not tested. A Jetson came later: see the next section.

## On a Jetson Orin Nano Super (2026-12-25): 10 Hz held for 10 minutes, with computing time to spare

A rented 8 GB board with JetPack 6 and CUDA 12.6, **not the Orin NX that the requirement names**. It has the same chip family, fewer CPU cores and half the memory of the 16 GB NX. The pass marks were set beforehand in [jetson-week.md](jetson-week.md). One flight, test1 seed 301, 10 minutes and 11.9 km long, made beforehand and played by a program of its own.

| Check | Mark | Result |
|---|---|---|
| The matcher's answers against the laptop's, 41 matches | Within 0.5 m | Pass: at most 0.34 m, the same ones refused |
| Time for a match | None | 260 ms typical, 273 ms at worst |
| Live: fixes late | Fewer than 1 in 1000 | Pass: 0 of 6 001, 6 ms at worst |
| Live: pictures lost | None | Pass: 0 of 3 001 |
| Flat out, the filter waiting for each match | 1.43 x real time | Pass: 3.0 x |
| Throttling, by the board's own counters | None | Pass: none in the live flight |
| Memory of the whole board, live | Level at the end | Pass: 3.3 GB throughout |
| Half precision | Within 0.5 m | **Fail: up to 2.9 m off, other matches refused, only 5 % faster. Not used** |

| | Live | Flat out |
|---|---|---|
| Power into the board, mean | 5.0 W | 8.1 W |
| Hottest | 48 °C, level after 3 minutes | 53 °C, still rising after 4 minutes |
| Age of a match when used | 0.50 s typical, 0.60 s at worst | none |
| 95 % of fixes within | **10.5 m** | **10.26 m** |

- **The position misses 10 m, and the board is not the cause.** The laptop flew the same 10 minutes flat out with 95 % within 10.25 m, against 10.26 m on the board. The claimed error held all the time on both.
- This is not the 30-minute flight of the section above, though ground and seed are the same: the path depends on the length.
- **30 minutes live has not been shown.** Two attempts ended while the flight was being prepared, because the rental replaced its container.
- The board's cuSOLVER is older than its build of PyTorch expects, so the matcher failed at first. Its few small systems of equations are now solved on the CPU where that is so; the speeds above include it.
- Without `sudo` the power setting could be neither read nor changed. Power and temperature were read from the board's sensors, once a second.
- The figures were copied from the terminal. The full logs were lost with the rental.
- Not done: the Orin NX, power settings, 12 flights in a row, a camera's full data stream, real sensors and their drivers.
