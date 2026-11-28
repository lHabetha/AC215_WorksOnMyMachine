#!/usr/bin/env bash
# Runs ON the data box (infra/aws/ops/run.sh infra/aws/massgis/copy-raw.sh). Copies every MassGIS aerial year in
# years.txt (sent inline below) from MassGIS's public bucket (us-east-1) to our archive
# s3://earthgrep-data-094028239533-usw2/massgis/raw/<prefix>/, Infrequent Access (an archive: read once per NVMe refill).
# Each file goes through the box (download to a temp file, upload, remove the temp file), 16 at a time. A server-side
# copy does not work here: the box reaches S3 through the VPC's S3 endpoint, which refuses cross-region requests
# ("VPC endpoints do not support cross-region requests", seen 28 Nov 2026; the first run on 26 Nov stopped there).
# Safe to run again: a pass copies only files that are missing in the archive or have another size. Up to 4 passes
# per set. It never deletes anything in S3. At the end it writes massgis/raw/DONE with the file count and bytes per set.
set -euo pipefail
SRC=s3://download.massgis.digital.mass.gov/images
DST=s3://earthgrep-data-094028239533-usw2/massgis/raw
SETS="coq2025_jp2 coq2023_15cm_jp2 coq2021_15cm_jp2 coq2019_15cm_jp2 coq2013_30cm_jp2 coq2008_30cm_sid
coq2008_15cm_sid coq2005_hm_jp2_lossy coq2001_hm_sid bwoq90s_hm_sid"
log() { echo "$(date -u +%FT%TZ) [massgis-copy] $*"; }
TMP=${MASSGIS_TMP:-/var/tmp/massgis-copy}
PAR=${MASSGIS_PAR:-16}
mkdir -p "$TMP"
summary=$(mktemp)
export LC_ALL=C   # one sort order for sort and join
listing() {   # listing <bucket>/<prefix> <set> <region>: "<size> <path below the set>" per file, sorted by path
  aws s3 ls --recursive --region "$3" "$1/$2/" | awk -v d="/$2/" '{k = $0; sub(/^[^ ]+ +[^ ]+ +[^ ]+ +/, "", k)
    i = index(k, d); r = substr(k, i + length(d)); if (i && r != "") print $3, r}' | sort -k2   # r = "": a folder key
}
copy_one() {   # copy_one <set> <name>: MassGIS -> temp file -> archive
  local f
  f=$(mktemp "$TMP/part.XXXXXX")
  if aws s3 cp --only-show-errors --region us-east-1 "$SRC/$1/$2" "$f" &&
    aws s3 cp --only-show-errors --region us-west-2 --storage-class STANDARD_IA "$f" "$DST/$1/$2"; then
    rm -f "$f"
  else
    rm -f "$f"
    echo "copy failed: $1/$2" >&2
    return 1
  fi
}
export -f copy_one
export SRC DST TMP
for s in $SETS; do
  t0=$(date +%s)
  for pass in 1 2 3 4 5; do   # pass 5 only checks
    missing=$(join -1 2 -2 2 -a 1 -o 1.1,1.2,2.1 -e none <(listing "$SRC" "$s" us-east-1) \
      <(listing "$DST" "$s" us-west-2) | awk '$1 != $3 {print $2}')
    n_missing=$(printf '%s' "$missing" | grep -c . || true)
    [ "$n_missing" = 0 ] && break
    [ "$pass" = 5 ] && { log "FAILED: $s still misses $n_missing files after 4 passes"; exit 1; }
    log "$s pass $pass: $n_missing files to copy"
    printf '%s\n' "$missing" | xargs -P "$PAR" -I{} bash -c 'copy_one "$0" "$1"' "$s" {} || true
  done
  read -r n bytes < <(aws s3 ls --recursive --summarize "$DST/$s/" |
    awk '/Total Objects/{n=$3} /Total Size/{b=$3} END{print n+0, b+0}')
  log "done $s: $n files, $((bytes / 1000 ** 3)) GB in $(($(date +%s) - t0)) s"
  echo "$s $n $bytes" >>"$summary"
done
{ echo "# <set> <files> <bytes>, copied $(date -u +%FT%TZ) from $SRC"; cat "$summary"; } | aws s3 cp --quiet - "$DST/DONE"
log "all sets copied; $DST/DONE written"
