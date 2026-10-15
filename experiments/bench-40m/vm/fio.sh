#!/usr/bin/env bash
# Disk speed of the /mnt/data RAID with fio, labelled with the VM's machine type, as one JSON on stdout.
# Protocol of Phase A (results/phaseA-fio.json) at iodepth 64 throughout: a 64 GB file is written in full first
# (reading fallocated-but-unwritten extents returned zeros at a fake 2.65 GB/s on earthgrep-bench), then sequential
# 1 MiB read and write and random 4 KiB read, 30 s each, O_DIRECT. The random read also runs with 32 jobs, because 8
# jobs may not saturate a larger array.
#   bash vm/fio.sh [--dir /mnt/data] > results/phaseA-fio-<machine type>.json
set -euo pipefail

DIR=/mnt/data
while [[ $# -gt 0 ]]; do
  case $1 in
    --dir) DIR=$2; shift 2 ;;
    *) echo "usage: $0 [--dir DIR]" >&2; exit 2 ;;
  esac
done
md=http://metadata.google.internal/computeMetadata/v1/instance
machine=$(curl -sf -H Metadata-Flavor:Google $md/machine-type | awk -F/ '{print $NF}')
work=$(mktemp -d "$DIR/fio.XXXX")
trap 'rm -rf "$work"' EXIT
file=$work/data

common=(--filename="$file" --direct=1 --ioengine=libaio --iodepth=64 --group_reporting --output-format=json)
fio --name=fill --rw=write --bs=1M --size=64G "${common[@]}" >"$work/fill.json"
fio --name=seqread --rw=read --bs=1M --numjobs=4 --size=16G --offset_increment=16G --time_based --runtime=30 \
  "${common[@]}" >"$work/seqread.json"
fio --name=seqwrite --rw=write --bs=1M --numjobs=4 --size=16G --offset_increment=16G --time_based --runtime=30 \
  "${common[@]}" >"$work/seqwrite.json"
for jobs in 8 32; do
  fio --name=randread --rw=randread --bs=4k --numjobs=$jobs --size=64G --time_based --runtime=30 --norandommap \
    "${common[@]}" >"$work/randread-j$jobs.json"
done

python3 - "$work" "$machine" "$(fio --version)" "$(lsblk -dno NAME /dev/disk/by-id/google-local-nvme-ssd-* | wc -l)" <<'EOF'
import json, sys
from pathlib import Path

work, machine, version, n_ssd = Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4])


def summary(name: str) -> dict:
    job = json.loads((work / f"{name}.json").read_text())["jobs"][0]
    side = job["write"] if job["write"]["io_bytes"] else job["read"]
    pct = side["clat_ns"]["percentile"]
    return {
        "MBps": round(side["bw_bytes"] / 1e6, 1),
        "iops": round(side["iops"]),
        "clat_p50_us": round(pct["50.000000"] / 1e3, 1),
        "clat_p99_us": round(pct["99.000000"] / 1e3, 1),
    }


fill = json.loads((work / "fill.json").read_text())["jobs"][0]["write"]
out = {
    "machine_type": machine,
    "local_ssds": n_ssd,
    "fill_64G": {"MBps": round(fill["bw_bytes"] / 1e6, 1), "seconds": round(fill["runtime"] / 1e3, 1)},
    "seqread": summary("seqread"),
    "seqwrite": summary("seqwrite"),
    "randread": summary("randread-j8"),
    "randread_32jobs": summary("randread-j32"),
    "fio_version": version,
    "params": "direct=1 libaio iodepth=64 on the RAID0 at the data dir; fill: one 64 GB file bs=1M; seqread and "
    "seqwrite: bs=1M 4 jobs x 16 GB, 30 s; randread: bs=4k 8 (and 32) jobs over the 64 GB, 30 s",
}
print(json.dumps(out, indent=1))
EOF
