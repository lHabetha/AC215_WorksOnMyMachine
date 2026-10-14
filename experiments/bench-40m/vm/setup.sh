#!/usr/bin/env bash
# One-time (and repeatable) setup of the benchmark VM: RAID0 over the local NVMe SSDs at /mnt/data, packages, uv.
# Idempotent: every step checks its own result first, so re-running after a reboot only re-mounts.
# After a stop or a spot preemption the local SSDs come back blank; this script then rebuilds the empty array.
set -euo pipefail

MOUNT=/mnt/data
MD=/dev/md0

sudo apt-get -qq update
sudo DEBIAN_FRONTEND=noninteractive apt-get -qq install -y mdadm tmux git build-essential fio >/dev/null

# GCP names local SSDs google-local-nvme-ssd-N (https://cloud.google.com/compute/docs/disks/local-ssd).
mapfile -t ssds < <(ls /dev/disk/by-id/google-local-nvme-ssd-* 2>/dev/null)
if [[ ${#ssds[@]} -ne 2 ]]; then
  echo "expected 2 local NVMe SSDs, found ${#ssds[@]}: ${ssds[*]:-none}" >&2
  exit 1
fi

if [[ ! -e $MD ]]; then
  sudo mdadm --assemble $MD "${ssds[@]}" 2>/dev/null ||
    sudo mdadm --create $MD --level=0 --raid-devices=2 --run "${ssds[@]}"
fi
# Without a conf entry the array re-assembles as /dev/md127 after a reboot.
if ! grep -q "^ARRAY $MD " /etc/mdadm/mdadm.conf; then
  sudo mdadm --detail --brief $MD | sudo tee -a /etc/mdadm/mdadm.conf >/dev/null
fi

if ! sudo blkid $MD >/dev/null; then
  # -m 0: no root-reserved blocks on a data-only disk; lazy init off so the first writes run at full speed.
  sudo mkfs.ext4 -q -F -m 0 -E lazy_itable_init=0,lazy_journal_init=0 $MD
fi

sudo mkdir -p $MOUNT
if ! mountpoint -q $MOUNT; then
  sudo mount -o noatime,discard $MD $MOUNT
fi
sudo chown "$(id -u):$(id -g)" $MOUNT

if [[ ! -x $HOME/.local/bin/uv ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
fi

df -h $MOUNT | tail -1
echo "uv $("$HOME/.local/bin/uv" --version | cut -d' ' -f2)"
