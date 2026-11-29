#!/bin/bash
shutdown -h +720 "assessor batch 12 h limit"
exec > /var/log/ma-batch.log 2>&1
set -x
D=$(lsblk -dno NAME,MODEL | awk '/Instance Storage/{print "/dev/"$1}')
set -- $D
if [ $# -gt 1 ]; then apt-get -q -y -o DPkg::Lock::Timeout=600 install mdadm; mdadm --create /dev/md0 --level=0 --raid-devices=$# "$@" --run; DEV=/dev/md0; else DEV=$1; fi
mkfs.xfs -f $DEV && mkdir -p /nvme && mount $DEV /nvme && chown ubuntu /nvme
export DEBIAN_FRONTEND=noninteractive
apt-get -q -y -o DPkg::Lock::Timeout=600 update
apt-get -q -y -o DPkg::Lock::Timeout=600 install curl unzip jq htop libgl1 libglib2.0-0
curl -fsSL https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip -o /root/a.zip && unzip -q /root/a.zip -d /root && /root/aws/install
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
sudo -u ubuntu bash -c 'cd /nvme && mkdir -p raw out code && uv venv -q --python 3.12 env && uv pip install -q --python env/bin/python geopandas pyogrio rasterio shapely numpy pandas scipy scikit-image scikit-learn opencv-python-headless pillow pyarrow pyproj segmentation-models-pytorch==0.6.0 timm==1.0.31 safetensors && uv pip install -q --python env/bin/python torch torchvision --index-url https://download.pytorch.org/whl/cpu'
touch /nvme/READY
