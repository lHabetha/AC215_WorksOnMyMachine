#!/usr/bin/env bash
# Download the public-domain source files energy_build.py reads (US federal data, no login), into <datadir>:
#   eia860m/october_generator2026.xlsx   EIA-860M, October 2026 (https://www.eia.gov/electricity/data/eia860m/)
#   uspvdb/uspvdb.zip                    USPVDB GeoJSON (https://energy.usgs.gov/uspvdb/)
#   uswtdb/uswtdb.zip                    USWTDB CSV (https://energy.usgs.gov/uswtdb/)
#   eia861m/net_metering2026.xlsx, eia861m/small_scale_solar_2026.xlsx   EIA-861M (https://www.eia.gov/electricity/data/eia861m/)
# Then:  python -I infra/aws/osm/energy_build.py <datadir> energy_us.gpkg
#   energy_fetch.sh <datadir> [eia860m month file, default october_generator2026.xlsx]
set -euo pipefail
DIR=${1:?usage: energy_fetch.sh <datadir> [month file]}
MONTH=${2:-october_generator2026.xlsx}
mkdir -p "$DIR"/{eia860m,uspvdb,uswtdb,eia861m}
get() {  # url... -> first one that returns the expected type (EIA moves older months to archive/)
  local out=$1; shift
  for u in "$@"; do
    if curl -fsSL --retry 3 -o "$out.part" "$u" && ! file -b "$out.part" | grep -qi html; then mv "$out.part" "$out"; echo "$out <- $u"; return 0; fi
  done
  rm -f "$out.part"; echo "failed: $out" >&2; return 1
}
get "$DIR/eia860m/$MONTH" "https://www.eia.gov/electricity/data/eia860m/xls/$MONTH" \
  "https://www.eia.gov/electricity/data/eia860m/archive/xls/$MONTH"
get "$DIR/uspvdb/uspvdb.zip" https://energy.usgs.gov/uspvdb/assets/data/uspvdbGeoJSON.zip
get "$DIR/uswtdb/uswtdb.zip" https://energy.usgs.gov/uswtdb/assets/data/uswtdbCSV.zip
for f in net_metering2026.xlsx small_scale_solar_2026.xlsx; do
  get "$DIR/eia861m/$f" "https://www.eia.gov/electricity/data/eia861m/xls/$f" "https://www.eia.gov/electricity/data/eia861m/archive/xls/$f"
done
unzip -l "$DIR/uspvdb/uspvdb.zip" | grep -o 'uspvdb_v[0-9_]*\.geojson' | head -1
unzip -l "$DIR/uswtdb/uswtdb.zip" | grep -o 'uswtdb_V[0-9_]*\.csv' | head -1
