# One week on a Jetson Orin NX: plan

A plan, written 2026-12-24 before any run on a board. Pass marks are set here first, so that they
cannot be fitted to the results. Setting up and the first measurement are in [jetson.md](jetson.md).

## What a week can settle, and what it cannot

| Question | Settled by the board? |
|---|---|
| Can an Orin NX compute 10 fixes a second with the trained matcher? | Yes |
| At which power setting, how hot, and for how long? | Yes, for that board and its cooling |
| Does it keep up with a camera's full data stream, recorded to disk as it flies? | Yes, short of the camera's own driver |
| Is the position within 10 m? | **No.** A faster computer does not change the map or the matcher |

The 10 m question needs a night flight of our own with a survey-grade GPS log. No public data set
found on 2026-12-24 replaces it:

| Data set | Why it does not settle 10 m |
|---|---|
| Boson-nighttime, the rest of it | Its maps are out of line by up to about 12 m on one ground. The matcher was trained on the part not yet used |
| Caltech Aerial RGB-Thermal | Real thermal, motion sensors and GPS, but the camera looks 20 or 45 degrees off, not straight down |
| NASA/JPL thermal-inertial night flights | Flown in a small test yard with motion-capture cameras: far too low for map matching |

So more downloaded data is not what the week needs.

## Data to put on the board: about 80 GB

| What | Size | Why |
|---|---|---|
| Software, matcher, satellite map, six stitched grounds | 10 GB | Needed by every run |
| 12 recorded flights of 30 minutes, 1.8 GB each: six grounds, seeds 401 and 402 | 22 GB | Made beforehand, so that simulating does not disturb timing or power figures |
| One 30-minute stream at a 640 x 512 camera's full size, 9 pictures a second | 11 GB | The load of an export-limited camera |
| The same at 30 pictures a second | 35 GB | The load of an unrestricted camera |

Ask for 100 GB free on an NVMe drive, not an SD card. Everything is made by our own simulator over the
grounds already in use; nothing new is downloaded. The flights can be made on the board itself overnight.

## The week

| Day | Work | Pass mark |
|---|---|---|
| 1 | Install, one-minute trial, the one-hour measurement | Matcher agrees within 0.5 m. Fewer than 1 fix in 1000 late. 1.43 times real time or more |
| 2 | Make the recorded flights and streams overnight | Files read back whole |
| 3 | The same 10-minute flight at each power setting the board offers | Name the lowest setting that meets the day 1 marks |
| 4 | Half precision for the matcher, if day 3 leaves little to spare | Answers within 0.5 m of full precision, or it is not used |
| 5 | The 12 flights live, one after another: 6 hours without a rest | Day 1 marks on all 12. No throttling. Memory level at the end |
| 6 | Two flights with the full camera stream read, reduced and recorded at the same time | Day 1 marks. No picture dropped |
| 7 | Spare day; copy the results back; wipe the board | Results in `docs/results.md`, good or bad |

Accuracy is written down for every flight. **Expect misses:** two of the three test grounds missed 10 m
on the laptop, and the board should give the same errors. That is not a failure of the Jetson.

If day 1 fails, days 3 to 6 give way to making it fast enough.

## Commands, on the board

Day 1 is in [jetson.md](jetson.md). The rest is `~/gpsdenied/scripts/jetson/week.sh`, run as
`nohup ~/gpsdenied/scripts/jetson/week.sh twelve > ~/twelve.log 2>&1 &` so that it outlives the connection.

| Day | Command | Notes |
|---|---|---|
| 2 | `week.sh make` | About 70 GB, overnight. Ends by reading every file back |
| 3 | `week.sh power` | Needs `sudo` without a password. A setting that needs a restart is named; restart, then give the command again |
| 4 | `week.sh half` | Stops if half precision gives other answers |
| 5 | `week.sh twelve` | Add `half` if day 4 says so |
| 6 | `week.sh camera` | Records every full-size picture into one 4 GB file that starts again when full |
| any | `week.sh table` | Every result so far against the marks |

All of this was rehearsed on a Mac on 2026-12-24 with flights of 20 to 150 seconds and made-up power and
throttling figures. Half precision could not be: that processor is far too slow at it.

What is done is skipped, so after a stop give the same command again. `scripts/jetson/pull.sh` brings
the results back. Look at the table after each day: `NOT KNOWN: no throttling` means that the board does not
show its throttling counters, as a rented container may not, and that mark cannot be given.

The sensors run as a program of their own and send each sample when it is due. Both programs read one
clock, so time lost on the way counts as lateness. A picture that cannot be sent within 0.4 s is lost,
and counted. A real camera and its driver would behave differently; this does not test them.

## Terms of use

Boson-nighttime is tagged MIT, but access to it is granted "solely for non-commercial research and
educational purposes". The matcher's code is MIT; its trained weights came from that data, and their page
states no licence. Timing tests on a board are research. **A product needs weights trained on data we may use
commercially, or written permission from the authors.** The terms of the satellite pictures need
checking too. Our own night flight would supply training data as well as ground truth.

At the end of the week, delete the data set's pictures and the matcher from the board.
