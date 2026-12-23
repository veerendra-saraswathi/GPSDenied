#!/bin/sh
# Copy the results back from the board to data/jetson here:  pull.sh user@host [ssh port]
set -eu
cd "$(dirname "$0")/../.."
mkdir -p data/jetson
rsync -az --partial -e "ssh -p ${2:-22}" "$1:gpsdenied/results-*" data/jetson/
ls data/jetson
