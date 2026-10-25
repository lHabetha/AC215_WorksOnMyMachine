#!/usr/bin/env bash
# One-time (and repeatable) setup of an index-build VM (copied from experiments/bench-40m/vm/setup.sh, frozen): RAID0 over all its local NVMe SSDs at /mnt/data, packages, uv.
# Idempotent: every step checks its own result first.
#   - in-guest reboot: the array re-assembles from mdadm.conf (possibly as /dev/md127); this script only re-mounts.
#   - stop / spot preemption: the local SSDs come back blank; this script builds a new empty array.
# It only ever creates an array or a filesystem on disks that carry no signature at all, so it cannot format data.
set -euo pipefail

MOUNT=/mnt/data
CONF=/etc/mdadm/mdadm.conf

sudo apt-get -qq update
sudo DEBIAN_FRONTEND=noninteractive apt-get -qq install -y mdadm tmux git build-essential fio >/dev/null

# GCP names local SSDs google-local-nvme-ssd-N (https://cloud.google.com/compute/docs/disks/local-ssd). The count
# depends on the machine type (2 on earthgrep-bench, 6 on c4d-highmem-64-lssd), so the array takes all of them.
mapfile -t ssds < <(readlink -f /dev/disk/by-id/google-local-nvme-ssd-* 2>/dev/null)
if [[ ${#ssds[@]} -lt 2 ]]; then
  echo "expected at least 2 local NVMe SSDs for a RAID0, found ${#ssds[@]}: ${ssds[*]:-none}" >&2
  exit 1
fi

# An array that is already running on these SSDs (any md name) is used as it is.
md=$(awk -v d="$(basename "${ssds[0]}")" '$1 ~ /^md/ && $0 ~ d { print "/dev/" $1 }' /proc/mdstat)
if [[ -z $md ]]; then
  md=/dev/md0
  if [[ -z $(sudo wipefs --noheadings "${ssds[@]}") ]]; then
    sudo mdadm --create $md --level=0 --raid-devices=${#ssds[@]} --run "${ssds[@]}"
  else
    sudo mdadm --assemble $md "${ssds[@]}"  # signatures present: assemble or stop here, never re-create
  fi
fi

# mdadm.conf (and its copy in the initramfs) must name the current array, or a reboot assembles a stale UUID.
line=$(sudo mdadm --detail --brief "$md")
if ! grep -qxF "$line" $CONF; then
  sudo sed -i '/^ARRAY /d' $CONF
  echo "$line" | sudo tee -a $CONF >/dev/null
  sudo update-initramfs -u
fi

# blkid -p: exit 0 = has a filesystem, 2 = no signature at all; anything else (e.g. 8, ambiguous) stops here.
rc=0
sudo blkid -p "$md" >/dev/null || rc=$?
if [[ $rc -eq 2 ]]; then
  # -m 0: no root-reserved blocks on a data-only disk; lazy init off so the first writes run at full speed.
  sudo mkfs.ext4 -q -m 0 -E lazy_itable_init=0,lazy_journal_init=0 "$md"
elif [[ $rc -ne 0 ]]; then
  echo "blkid -p $md exited $rc; not touching it" >&2
  exit 1
fi

sudo mkdir -p $MOUNT
if ! mountpoint -q $MOUNT; then
  sudo mount -o noatime,discard "$md" $MOUNT
fi
sudo chown "$(id -u):$(id -g)" $MOUNT

if [[ ! -x $HOME/.local/bin/uv ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null
fi

df -h $MOUNT | tail -1
echo "array $md, uv $("$HOME/.local/bin/uv" --version | cut -d' ' -f2) (add ~/.local/bin to PATH: source ~/.local/bin/env)"
