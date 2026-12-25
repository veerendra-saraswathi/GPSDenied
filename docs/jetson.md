# Timing on a Jetson Orin NX

The requirement names the Orin NX. These scripts measure whether it can fly the software live. They
ran on a Jetson Orin Nano Super on 2026-12-25 ([results](results.md)), **not yet on an Orin NX**. That board
was a rented container without `sudo`, `nvpmodel` or `tegrastats`, so the power settings are untested.

The board needs JetPack 6 with its CUDA libraries (`nvidia-jetpack`), SSH access, `sudo`, and about
20 GB free. If the SSH key is not your default one, add it first with `ssh-add`. The pictures are from
a data set that is not part of this repository.

| Step | Where | Command |
|---|---|---|
| Keep answers known to be right | laptop | `PYTHONPATH=src data/venv-match/bin/python scripts/jetson/matcher_check.py save` |
| Copy about 300 MB | laptop | `scripts/jetson/push.sh user@host port` |
| Choose the power mode and note it | board | `sudo nvpmodel -q` |
| Install | board | `~/gpsdenied/scripts/jetson/setup.sh` |
| Trial of every step | board | `~/gpsdenied/scripts/jetson/measure.sh 60` |
| Measure, about an hour | board | `nohup ~/gpsdenied/scripts/jetson/measure.sh > ~/measure.log 2>&1 &` |
| Copy the results to `data/jetson` | laptop | `scripts/jetson/pull.sh user@host port` |

The trial shows only that every step runs. Its accuracy, and a FAIL in the last table, mean nothing: one
minute is too short.

`measure.sh` leaves a folder `~/gpsdenied/results-…`:

- `matcher.txt`: whether the matcher's answers agree with the laptop's, and the time for one. It
  stops here if they differ by 0.5 m or more: a graphics chip can give wrong answers without an error.
- `live.json`: a 30-minute live flight: fixes sent, late ones, accuracy, age of the matches.
- `flat-out.json`: how much faster than real time it runs when not paced. The goal is 1.43 times or
  more, which leaves 30 % of the computing time to spare.
- `tegrastats.txt`: power, temperature and memory once a second, from before the flight to the end.

Preparing the flight's simulated sensor data takes some minutes before take-off, and is not part of
what would run on the vehicle: `live.log` gives the second of take-off, to cut it from the power log.

What comes after this, and the marks to pass, is in [jetson-week.md](jetson-week.md).
