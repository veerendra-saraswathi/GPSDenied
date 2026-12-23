#!/bin/bash
# On the board, after setup.sh: does the matcher agree, does a live flight hold 10 Hz, what is to spare.
#   measure.sh 60     a trial of every step, to find problems early
#   measure.sh        the real one, a 30-minute flight; run it under nohup: it takes about an hour
set -euo pipefail
seconds=${1:-1800}; flat=$((seconds < 300 ? seconds : 300))
cd ~/gpsdenied
. ./env.sh
out=results-$(date +%Y%m%d-%H%M); mkdir -p "$out"
{ cat /etc/nv_tegra_release; cat /proc/device-tree/model | tr -d '\0'; echo; sudo -n nvpmodel -q; nproc; } > "$out/board.txt" 2>&1 || true
venv/bin/python scripts/jetson/matcher_check.py check | tee "$out/matcher.txt"  # stops here if the answers differ
tegrastats --interval 1000 > "$out/tegrastats.txt" & stats=$!
trap 'kill $stats 2>/dev/null || true' EXIT
venv/bin/python scripts/live_flight.py test1 --seed 301 --duration "$seconds" --json "$out/live.json" 2>&1 |
  while IFS= read -r line; do echo "$(date +%s) $line"; done | tee "$out/live.log"
# Flat out, the filter waiting for each match: 1.43 times real time or more leaves 30 % to spare.
venv/bin/python scripts/boson_flights.py fly test1 --seeds 301 --duration "$flat" --modes sthn --jobs 1 --data data/boson \
  --work data/boson/work --sthn data/boson/STHN --weights data/boson/models/two-stages --json "$out/flat-out.json" | tee "$out/flat-out.txt"
echo "done: $out"
