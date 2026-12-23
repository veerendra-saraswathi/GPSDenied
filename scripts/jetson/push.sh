#!/bin/sh
# Copy what the board needs (about 300 MB) to ~/gpsdenied there:  push.sh user@host [ssh port]
set -eu
cd "$(dirname "$0")/../.."
[ -f data/boson/matcher-reference.npz ] || { echo "first: scripts/jetson/matcher_check.py save"; exit 1; }
rsync -az --partial --relative --exclude .git --exclude __pycache__ -e "ssh -p ${2:-22}" \
  src scripts data/boson/STHN data/boson/maps data/boson/models/two-stages data/boson/work/test[0-2].npz data/boson/work/val[0-2].npz \
  data/boson/matcher-reference.npz "$1:gpsdenied/"
