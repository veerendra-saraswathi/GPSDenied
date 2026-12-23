#!/bin/bash
# On the board (JetPack 6, Python 3.10): install what the matcher needs in ~/gpsdenied/venv.
set -euo pipefail
cd ~/gpsdenied
# For the record only: a board rented as a container may not show these.
{ cat /etc/nv_tegra_release; cat /proc/device-tree/model | tr -d '\0'; echo; } || true
free -h | head -2; df -h ~ | tail -1
python3 -m venv venv || { sudo apt-get install -y python3-venv && python3 -m venv venv; }
venv/bin/pip install -q --upgrade pip
# Builds for the board's GPU. PyPI has the same version without support for it, and pip would prefer
# that one, so take these two from the board's index only and everything else from PyPI.
venv/bin/pip install -q --no-deps torch==2.8.0 torchvision==0.23.0 --index-url https://pypi.jetson-ai-lab.io/jp6/cu126
venv/bin/pip install -q "numpy<2" filelock fsspec jinja2 networkx sympy typing_extensions kornia==0.7.4 safetensors pillow h5py \
  opencv-python-headless==4.11.0.86 matplotlib scikit-learn scikit-image tqdm pyyaml huggingface_hub
echo 'export PYTHONPATH=src PYTHONWARNINGS=ignore OPENBLAS_NUM_THREADS=1' > env.sh
. ./env.sh
# The board's build of torch uses the system's OpenBLAS and JetPack's CUDA libraries.
[ -e /usr/lib/aarch64-linux-gnu/libopenblas.so.0 ] || { sudo apt-get update -q && sudo apt-get install -y -q libopenblas0; }
missing=$(ldd venv/lib/python3*/site-packages/torch/lib/*.so | awk '/not found/ && !/libtorch|libc10|libshm/ {print $1}' | sort -u)
[ -z "$missing" ] || echo "Not found by the system. If torch fails next, try: sudo apt-get install nvidia-jetpack" $missing
venv/bin/python -c "import torch, torchvision; print(torch.__version__, 'GPU:', torch.cuda.is_available()); assert torch.cuda.is_available()"
PYTHONPATH=src:scripts venv/bin/python -c "from pathlib import Path; from boson_learned import load_sthn; d = Path('data/boson'); load_sthn(d / 'STHN', d / 'models/two-stages'); print('the matcher loads')"
