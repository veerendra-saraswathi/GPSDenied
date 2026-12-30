# Stage 1: the bench test

Answers two questions before any flight: how late is each sensor, and how is the camera turned against the motion sensor?
At 25 m/s a delay of 40 ms that nobody knows about is 1 m of error, and a camera 0.5 degrees off is 4 m from 480 m up.

**So far this has only run on made-up recordings.** No hardware has been bought.

## Pass marks, set beforehand

| | Mark |
|---|---|
| Delay of camera, altimeter and RTK against the motion sensor | Known to 5 ms, and within 5 ms again after everything was switched off and on |
| Camera angle | Known to 0.1 degrees, and the same again within 0.1 |
| Weight of all sensors, cables and mount | 500 g or less, on a scale |

A delay may be long, because it is corrected. It must be known, and stay the same. The barometer is recorded but its delay is not
measured: at a climb of 3 m/s, 50 ms is 15 cm.

## Set-up

1. Fix all sensors to the plate they will fly on. Put the RTK antenna on a stiff arm about 1 m long, fixed to the same plate.
2. Work outdoors, with open sky for the RTK. Hold the plate on a tripod head that turns freely, so that it turns about one spot.
3. Point the camera at something **more than 50 m away** with plenty of warm and cold detail, such as buildings and trees. Nothing
   close may be in view. Fix the lens focus first and do not touch it again.
4. The altimeter must hit one flat surface all the time while the plate turns. How far away depends on how coarse it is. For one that is good to
   0.5 m, such as the [GRF-500](sensor-choice.md), simulated at 10 readings a second and turned 18 degrees each way:

   | Surface | Time | Delay known to |
   |---|---|---|
   | 25 m away | 3 minutes | 9 to 18 ms: fails |
   | 100 m away | 3 minutes | 3 to 4 ms |
   | 200 m away | 3 minutes | 1 to 2 ms |

   At 100 m that takes a flat surface some 65 m across, which few places have. If there is none, the mark is not met on the bench, and
   the delay is measured in the first flight over a flat field instead. If camera and altimeter cannot both be served at once, make two recordings.

## Recording

1. Start recording. Leave the plate **untouched for 10 seconds**.
2. Turn it by hand for at least **90 seconds**, about all three axes, 10 to 20 degrees each way, once every 2 to 3 seconds. Smooth, never jerky.
3. Find how the lens bends the picture. The number is its focal length over its pixel size, here 4.9 mm / 12 um:
   `python -m gpsdenied.bench lens first.gdrec --focal-px 408 --save lens.json`
   It passes if the two halves of the recording agree within 0.1 degrees. No test chart is needed: the motion sensor says how far
   the plate turned, and so where everything in one picture must appear in the next.
   Then check the delays: `python -m gpsdenied.bench check first.gdrec --lens lens.json --save delays.json`
4. Switch **everything** off and on, the computer too. Record again, and check it against the first:
   `python -m gpsdenied.bench check second.gdrec --lens lens.json --against delays.json`
   Use the lens found from the **first** recording: that is what tests it.

For a camera whose pictures are straight already, leave out the lens step and give `--hfov` with the view angle of their middle square.

## If it fails

| Message | Likely reason |
|---|---|
| the pictures do not follow the turning | Something close by in view, too little contrast, or the camera's automatic contrast is on: record raw counts |
| lens angle | The real view angle is not what `--hfov` says, or the lens bends the picture: find it with `lens` |
| the two halves disagree | Something close by in view, the plate moved as well as turned, or the turning did not bring detail to the edges |
| delay known to more than 5 ms | Turned too slowly, too little, or not about all axes; or the recording is too short |
| the turning explains only ... of its readings | Altimeter left the wall; the arm bends; or the plate moved as well as turned |
| delay moved | The delay depends on how the sensor started: use a trigger or pulse wire instead of the arrival time |
| clock does not run evenly | The sensor's clock jumps or warms up; let it run for 10 minutes first |

## What it was tried on

Three made-up recordings of 90 s, with delays of 18 to 82 ms, clocks up to 40 millionths fast or slow, samples arriving
late at random, a closing shutter, missing readings and the RTK's day ending half way:

| | Worst error |
|---|---|
| Camera delay | under 0.1 ms |
| Altimeter delay, for one good to 0.05 m | 1.8 ms |
| RTK delay | 0.9 ms |
| Camera angle | 0.01 degrees |

Real sensors will do worse. The made-up camera has a perfect lens, turns exactly on the spot, takes each picture in an instant, and
looks at something infinitely far away.

The lens step was tried on made-up 95 degree lenses at a quarter of the real pixels (160 x 128). Two of them followed a different law
from the program's own, had their axis 2 to 3 pixels off centre, and one was mounted 3 to 4 degrees off with its focal length given 5 % wrong. A pixel then points
within 0.02 degrees of the truth, lens and mounting angle together, and the delay is within 0.1 ms. Making a full 640 x 512 picture straight takes 8 to 9 ms on a laptop; not yet timed on
the Jetson. The matcher has not been tried on straightened pictures.

## Drivers

| Sensor | State |
|---|---|
| RTK receiver | `record_gnss` reads standard NMEA GGA sentences from its serial port. Not tried on a receiver |
| Camera, motion sensor, altimeter, barometer | To be written once the models are chosen. Each is a small loop that calls `Recorder.write` as data arrives |

The RTK positions are in the recording for judging, and are never handed to the estimator.
