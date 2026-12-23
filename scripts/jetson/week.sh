#!/bin/bash
# On the board, after setup.sh and measure.sh: the rest of docs/jetson-week.md. Run each under nohup.
#   week.sh make            day 2: the 12 flights and the two camera streams, about 70 GB, overnight
#   week.sh power           day 3: one flight at each power setting; needs sudo without a password
#   week.sh half            day 4: is the matcher in half precision as good, and faster?
#   week.sh twelve [half]   day 5: the 12 flights live, one after another, 6 hours
#   week.sh camera [half]   day 6: two flights from a camera's full pictures, recording them all
#   week.sh table           the results against the marks
# What is already done is skipped, so after a stop or a restart give the same command again.
# For a trial:  FLIGHTS=data/trial RESULTS=results-trial DURATION=60 week.sh ...
set -euo pipefail
cd ~/gpsdenied
. ./env.sh
flights=${FLIGHTS:-data/flights}; results=${RESULTS:-results-week}; sys=${SYSFS:-/sys/class}
grounds=${GROUNDS:-test0 test1 test2 val0 val1 val2}; seeds=${SEEDS:-401 402}; first=${FIRST:-test1-401}
flight() { venv/bin/python scripts/recorded_flight.py "$@"; }

# Counted by the hardware each time it slowed the chips down for too much current or power.
throttles() {
  for f in "$sys"/hwmon/hwmon*/oc*_event_cnt; do if [ -r "$f" ]; then echo "$(basename "$f") $(cat "$f")"; fi; done
}
# What the system holds back because of heat, every 5 seconds. Fans are not holding back.
cooling() {
  while sleep 5; do
    for d in "$sys"/thermal/cooling_device*; do
      [ -r "$d/cur_state" ] || continue
      case $(cat "$d/type") in *fan*) ;; *) echo "$(basename "$d") $(cat "$d/type") $(cat "$d/cur_state")" ;; esac
    done
  done
}
finish() { kill $(jobs -p) 2>/dev/null || true; wait 2>/dev/null || true; }
trap finish EXIT

# run NAME, then what to give recorded_flight.py fly. A flight that fails does not stop the others.
run() {
  local out=$results/$1 kind=live ok=0; shift
  case " $* " in *" --flat-out "*) kind=flat-out ;; esac
  if [ -e "$out/done" ]; then echo "$out $kind: already done"; return; fi
  mkdir -p "$out"; rm -f "$out"/*.json
  { date; sudo -n nvpmodel -q; } > "$out/board.txt" 2>&1 || true
  throttles > "$out/throttle-before.txt"
  tegrastats --interval 1000 > "$out/tegrastats.txt" & local stats=$!
  cooling > "$out/cooling.txt" & local cool=$!
  flight fly "$@" --json "$out/$kind.json" > "$out/$kind.log" 2>&1 || ok=$?
  kill $stats $cool 2>/dev/null || true; wait $stats $cool 2>/dev/null || true
  throttles > "$out/throttle-after.txt"
  if [ $ok = 0 ]; then touch "$out/done"; echo "$out $kind: finished"; else echo "$out $kind: FAILED, see $out/$kind.log"; fi
}
half=""; [ "${2:-}" = half ] && half=--half
length=${DURATION:+--seconds $DURATION}

case ${1:-} in
make)
  # Three at once: each holds about 3 GB until it is written.
  for s in $seeds; do for g in $grounds; do echo "$flights/$g-$s"; done; done |
    xargs -P 3 -I{} venv/bin/python scripts/recorded_flight.py make {} $length
  for hz in ${STREAMS-9 30}; do flight make "$flights/$first" --raw-hz $hz --jobs "$(nproc)"; done
  for d in "$flights"/*/; do flight check "${d%/}"; done
  ;;
power)
  was=$(sudo -n nvpmodel -q | tail -1) || { echo "this needs sudo without a password: sudo nvpmodel -q must work"; exit 1; }
  # Lines such as:  < POWER_MODEL ID=0 NAME=15W >
  modes=$(sed -nE 's/^<[[:space:]]*POWER_MODEL[[:space:]]+ID=([0-9]+)[[:space:]]+NAME=([^ >]+).*/\1 \2/p' "${NVPMODEL_CONF:-/etc/nvpmodel.conf}")
  # The setting in use first: after a restart into a new one, that is the one to measure.
  modes=$(echo "$modes" | grep "^$was " || true; echo "$modes" | grep -v "^$was " || true)
  while read -r id name <&3; do
    [ -n "$id" ] || continue
    if [ -e "$results/power-$name/done" ] && [ -e "$results/power-$name-flat-out/done" ]; then echo "$name: already done"; continue; fi
    sudo -n nvpmodel -m "$id" < /dev/null || true
    if [ "$(sudo -n nvpmodel -q | tail -1)" != "$id" ]; then
      echo "$name NEEDS A RESTART: sudo nvpmodel -m $id && sudo reboot, then week.sh power again"; continue
    fi
    sleep "${SETTLE:-60}"
    run "power-$name" "$flights/$first" --seconds "${DURATION:-600}"
    run "power-$name-flat-out" "$flights/$first" --seconds "${DURATION:-120}" --flat-out
  done 3<<< "$modes"
  sudo -n nvpmodel -m "$was" < /dev/null || true
  echo "power setting is now: $(sudo -n nvpmodel -q | tr '\n' ' ')"
  ;;
half)
  mkdir -p "$results"
  venv/bin/python scripts/jetson/matcher_check.py check --half | tee "$results/half.txt"  # stops here if not as good
  run half "$flights/$first" --seconds "${DURATION:-120}" --flat-out --half
  ;;
twelve)
  for s in $seeds; do for g in $grounds; do run "twelve-$g-$s" "$flights/$g-$s" $length $half; done; done
  ;;
camera)
  for hz in 9 30; do run "camera-${hz}hz" "$flights/$first" --raw-hz $hz $length $half; done
  ;;
table) ;;
*) sed -n '2,11s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
if [ -d "$results" ]; then flight table "$results" | tee "$results/table.txt" || true; fi
