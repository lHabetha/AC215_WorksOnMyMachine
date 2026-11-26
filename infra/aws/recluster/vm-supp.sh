
# --- body: older years (2017..YEAR-1) of the regions added on 26 Nov 2026, assigned to each year's live centroids ---
# The live yearly builds (index/l<level>-<year>/<build>/) hold the old regions; this adds the new ones as a supplement
# build per year with the SAME centroids.f32, so a later merge (or a reader of both) sees one consistent layer.
# Output: @PREFIX@/index/l<level>-<year>/<build_id>/ and @PREFIX@/done/l<level>-<year>.
log "supplement start: $T CPUs, $MEMGB GB RAM, commit ${COMMIT:0:7}"
aws s3 cp --only-show-errors "$RC/2025-v1/regions.parquet" $N/regions/all.parquet || fail "regions download failed"
PY -c "
import geopandas as gpd, sys
from earthgrep_index.clusters.regionsets import EUROPE_ADDED_2026_11
g = gpd.read_parquet(sys.argv[1]); keep = {c[1] for c in EUROPE_ADDED_2026_11}
g = g[g.country.isin(keep)]; g.to_parquet(sys.argv[2]); print(len(g), 'regions', sorted(set(g.country)))
" $N/regions/all.parquet $N/regions/added.parquet >>$OUT/run.log 2>&1 || fail "added regions failed"
REGIONS=$N/regions/added.parquet
B=s3://$(echo "$PREFIX" | cut -d/ -f3)

newest() {   # newest LAYER: the newest build id under index/LAYER/ that has a manifest (as share.newest_builds)
  local b
  for b in $(aws s3 ls "$B/index/$1/" | awk '/PRE /{print $2}' | tr -d / | sort -r); do
    aws s3 ls "$B/index/$1/$b/manifest.json" >/dev/null 2>&1 && { echo "$b"; return 0; }
  done
  return 1
}

unit() {   # unit YEAR LEVEL K SAMPLE_FRAC WORKERS
  local y=$1 lv=$2 k=$3 frac=$4 w=$5 live bid t0
  aws s3 ls "$PREFIX/done/l$lv-$y" >/dev/null 2>&1 && { log "skip l$lv-$y (done)"; return 0; }
  live=$(newest "l$lv-$y") || fail "no live build of l$lv-$y"
  bid="aef-v1-$y-l$lv-k$k-supp-$STAMP"
  t0=$(date +%s)
  aws s3 cp --only-show-errors "$B/index/l$lv-$y/$live/centroids.f32" $N/work/cent-l$lv-$y.f32 || fail "centroids $live"
  log "build l$lv-$y $bid with the centroids of $live"
  PY -m earthgrep_index.clusters build --build-id $bid --store $N/store --scratch $N/work --cache-dir $N/cache \
    --year $y --level $lv --k $k --source sourcecoop --regions served --regions-file $REGIONS \
    --centroids $N/work/cent-l$lv-$y.f32 --sample-frac $frac --sample-size 2000000 \
    --workers $w --threads $T --shard-workers 8 --mem-budget-gb $MB >$OUT/build-l$lv-$y.out 2>&1 ||
    fail "build l$lv-$y failed"
  PY -m earthgrep_index.clusters verify --build-id $bid --store $N/store --scratch $N/work --cache-dir $N/cache \
    --year $y --level $lv --k $k --source sourcecoop --regions served --regions-file $REGIONS \
    --recall-regions EE SI LU --queries 5 --conus-queries 0 --source-cells 10 --min-cells 655360 --threads $T \
    >$OUT/verify-l$lv-$y.out 2>&1 || log "verify l$lv-$y failed (build kept)"
  cp $N/store/tmp-build/$bid/verify.json $OUT/verify-l$lv-$y.json 2>/dev/null
  cp $N/store/index/l$lv-$y/$bid/manifest.json $OUT/manifest-l$lv-$y.json 2>/dev/null
  echo "$live" >$OUT/live-l$lv-$y.txt
  aws s3 sync --only-show-errors --exclude manifest.json $N/store/index/l$lv-$y/$bid/ "$PREFIX/index/l$lv-$y/$bid/" &&
    aws s3 cp --only-show-errors $N/store/index/l$lv-$y/$bid/manifest.json "$PREFIX/index/l$lv-$y/$bid/manifest.json" ||
    fail "upload l$lv-$y failed"
  echo "$bid $live $(date -u +%FT%TZ)" | aws s3 cp --quiet - "$PREFIX/done/l$lv-$y"
  rm -rf $N/store/tmp-build/$bid $N/store/index/l$lv-$y/$bid $N/work/$bid
  log "end l$lv-$y after $(($(date +%s) - t0)) s"
  sync_up
}
for y in $(seq $((YEAR - 1)) -1 2017); do
  unit $y 40 65536 0.01 $W40
  unit $y 320 4096 0.25 $((T * 8 > 128 ? 128 : T * 8))
done
finish
