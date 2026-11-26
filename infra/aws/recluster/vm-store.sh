
# --- body: the change store over the reclustered layers --------------------------------------------------------------
# Newest year from the recluster build, older years from the live builds (index/) and, for the 8 added countries, the
# supplement builds; regions = those of the new newest year (Romania and Greece are gone). Same rule and settings as
# the live store (tau 0.90, 1024 x 256 trajectory clusters; docs/multiyear-change-store.md). The store goes to
# @PREFIX@/store/ (manifest.json last), then DONE.
log "store start: $T CPUs, $MEMGB GB RAM, commit ${COMMIT:0:7}"
B=s3://$(echo "$PREFIX" | cut -d/ -f3)
S=$N/scratch
mkdir -p $S
PY -m earthgrep_search.history build "$B" --out $OUT --scratch $S --tau 0.90 \
  --layer-roots history/recluster/@YEAR@-@VER@/index history/recluster/supp/index index >>$OUT/run.log 2>&1 ||
  fail "store build failed"
[ -f $S/store/manifest.json ] || fail "no store manifest"
log "upload store ($(du -sh $S/store | cut -f1))"
aws configure set default.s3.max_concurrent_requests 128
aws s3 sync --only-show-errors --exclude manifest.json $S/store/ "$PREFIX/store/" &&
  aws s3 cp --only-show-errors $S/store/manifest.json "$PREFIX/store/manifest.json" || fail "store upload failed"
du -sb $S/store >$OUT/store-bytes
finish
