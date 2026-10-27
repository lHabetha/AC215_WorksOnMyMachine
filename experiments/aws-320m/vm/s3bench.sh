#!/bin/bash
# S3 read throughput for "serve straight from S3": how fast can one box pull 1.5 GB, 7 GB and 40 GB of cluster
# blocks from S3 in parallel? Objects of 24-64 MB stand in for the per-cluster ranges a query reads from the state
# files. Reads go to RAM (/dev/shm) when they fit, else to the NVMe; caches are dropped before each read.
# Runs as ubuntu under systemd (unit eg-run); ends with shutdown (= terminate) unless KEEP=1.
set -uo pipefail
N=/mnt/nvme
R=$N/results
S3="s3://$BUCKET/aws-320m/$RUN"
DATA="s3://$BUCKET/s3bench-data"
mkdir -p $R
exec >> $R/run.log 2>&1
log() { echo "$(date -u +%FT%TZ) $*"; }

aws configure set default.s3.preferred_transfer_client crt
aws configure set default.s3.target_bandwidth 100Gb/s
{ nproc; free -g; curl -s -H "X-aws-ec2-metadata-token: $(curl -s -X PUT http://169.254.169.254/latest/api/token \
  -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')" http://169.254.169.254/latest/meta-data/instance-type; echo; } > $R/machine.txt

# Test objects, written once and shared by every bench VM: sets of 64 x 24 MB, 256 x 28 MB, 640 x 64 MB.
make_set() {  # name count size_mb
  if aws s3 ls "$DATA/$1/_complete" >/dev/null 2>&1; then return 0; fi
  head -c $(( $3 << 20 )) /dev/urandom > $N/obj.bin
  seq 1 $2 | xargs -P 32 -I{} aws s3 cp --only-show-errors $N/obj.bin "$DATA/$1/part-{}.bin"
  echo ok | aws s3 cp - "$DATA/$1/_complete"
}
log "make test sets"
make_set g1.5 64 24
make_set g7 256 28
make_set g40 640 64

for set in g1.5 g7 g40; do
  for rep in 1 2; do
    dest=/dev/shm/s3b
    [[ $set == g40 && $(free -g | awk '/^Mem:/{print $2}') -lt 96 ]] && dest=$N/s3b
    rm -rf $dest; mkdir -p $dest
    sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
    t0=$(date +%s.%N)
    aws s3 cp --only-show-errors --recursive --exclude _complete "$DATA/$set/" $dest/
    t1=$(date +%s.%N)
    bytes=$(du -sb $dest | cut -f1)
    python3 -c "import json,sys; s=$t1-$t0; print(json.dumps({'set':'$set','rep':$rep,'dest':'$dest','bytes':$bytes,'seconds':round(s,2),'GB_per_s':round($bytes/s/1e9,2),'vcpus':$(nproc)}))" | tee -a $R/s3bench.jsonl
    rm -rf $dest
  done
done
log "s3bench finished"
aws s3 sync --only-show-errors $R "$S3/results/"
[[ "${KEEP:-0}" == 1 ]] || sudo shutdown -h +1 "s3bench finished"
