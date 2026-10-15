#!/usr/bin/env bash
# Aggregate HTTPS throughput from Google's AEF bucket with plain curl range reads (no GDAL): N parallel transfers of
# the first 256 MiB of N distinct COGs: 16 + 64 + 128 = 208 tiles of the selection from index 1200 (the run of
# 15 Oct 2026 listed only 200, so its 128-way line moved 120 files). VM only; one line per parallelism.
set -euo pipefail
cd ~/repo
source ~/.local/bin/env
EARTHGREP_DATA_DIR=/mnt/data uv run python - <<'PY' > /tmp/urls.txt
from earthgrep.config import Settings
from earthgrep_ingest.run import select_land_tiles
for j in select_land_tiles(Settings().cache_dir, 2024, "gcs")[1200:1408]:
    print(j.url)
PY
echo "urls: $(wc -l < /tmp/urls.txt)"
rx() { awk 'NR > 2 && $1 != "lo:" { split($0, a, ":"); split(a[2], b, " "); s += b[1] } END { printf "%.0f\n", s }' /proc/net/dev; }
start=0
for n in 16 64 128; do
  r0=$(rx); t0=$(date +%s.%N)
  sed -n "$((start + 1)),$((start + n))p" /tmp/urls.txt | xargs -P "$n" -I{} curl -sS -o /dev/null -r 0-268435455 {}
  t1=$(date +%s.%N); r1=$(rx)
  start=$((start + n))
  python3 -c "print(f'parallel={$n} MB={($r1-$r0)/1e6:.0f} s={$t1-$t0:.1f} MB/s={($r1-$r0)/1e6/($t1-$t0):.0f}')"
done
