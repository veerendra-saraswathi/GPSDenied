#!/bin/bash
# On the board (JetPack 6, Python 3.10): install what the matcher needs in ~/gpsdenied/venv.
set -euo pipefail
cd ~/gpsdenied
cat /etc/nv_tegra_release; tr -d '\0' < /proc/device-tree/model; echo; free -h | head -2; df -h ~ | tail -1
python3 -m venv venv || { sudo apt-get install -y python3-venv && python3 -m venv venv; }
venv/bin/pip install -q --upgrade pip
# Builds for the board's GPU. PyPI has the same version without support for it, and pip would prefer
# that one, so take these two from the board's index only and everything else from PyPI.
venv/bin/pip install -q --no-deps torch==2.8.0 torchvision==0.23.0 --index-url https://pypi.jetson-ai-lab.io/jp6/cu126
venv/bin/pip install -q "numpy<2" filelock fsspec jinja2 networkx sympy typing_extensions kornia==0.7.4 safetensors pillow h5py \
  opencv-python-headless==4.11.0.86 matplotlib scikit-learn scikit-image tqdm pyyaml
echo 'export PYTHONPATH=src PYTHONWARNINGS=ignore OPENBLAS_NUM_THREADS=1' > env.sh
. ./env.sh
if ! venv/bin/python -c "import torch" 2> import.err; then
  grep -q cudss import.err || { cat import.err; exit 1; }
  venv/bin/pip install -q nvidia-cudss-cu12  # some builds need this library and do not bring it
  lib=$(find "$PWD/venv" -name 'libcudss.so.0*' | head -1)
  echo "export LD_LIBRARY_PATH=$(dirname "$lib"):\${LD_LIBRARY_PATH:-}" >> env.sh
  . ./env.sh
fi
venv/bin/python -c "import torch, torchvision; print(torch.__version__, 'GPU:', torch.cuda.is_available()); assert torch.cuda.is_available()"
