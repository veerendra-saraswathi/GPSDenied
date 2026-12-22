# Timing on a Jetson Orin NX

The requirement names the Orin NX. These scripts measure whether it can fly the software live. They
have been written and checked on a Mac, **not yet run on a Jetson**.

The board needs JetPack 6, SSH access, `sudo`, and about 20 GB free. The pictures are from a data set
that is not part of this repository.

| Step | Where | Command |
|---|---|---|
| Keep answers known to be right | laptop | `PYTHONPATH=src data/venv-match/bin/python scripts/jetson/matcher_check.py save` |
| Copy about 300 MB | laptop | `scripts/jetson/push.sh user@host port` |
| Choose the power mode and note it | board | `sudo nvpmodel -q` |
| Install | board | `~/gpsdenied/scripts/jetson/setup.sh` |
| Measure, about an hour | board | `nohup ~/gpsdenied/scripts/jetson/measure.sh > ~/measure.log 2>&1 &` |

`measure.sh` leaves a folder `~/gpsdenied/results-…`:

- `matcher.txt`: whether the matcher's answers agree with the laptop's, and the time for one. It
  stops here if they differ by 0.5 m or more: a graphics chip can give wrong answers without an error.
- `live.json`: a 30-minute live flight: fixes sent, late ones, accuracy, age of the matches.
- `flat-out.json`: how much faster than real time it runs when not paced. The goal is 1.43 times or
  more, which leaves 30 % of the computing time to spare.
- `tegrastats.txt`: power, temperature and memory once a second, from before the flight to the end.

Preparing the flight's simulated sensor data takes some minutes before take-off, and is not part of
what would run on the vehicle: `live.log` gives the second of take-off, to cut it from the power log.
