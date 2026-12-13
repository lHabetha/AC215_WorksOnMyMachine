# OpenStreetMap for the 43 countries (eg-osm-pg)

`earthgrep_tools.osm_find` with `EARTHGREP_OSM_BACKEND=postgis` reads OSM from our own PostGIS instead of the public
Overpass servers. Decided with Linus on 27 Oct 2026 (thread "Plan OSM storage for all regions").

```
 data box eg-data (r7i.xlarge, 10.40.1.11)
   :5432  app Postgres 16 (/data, 1 TB)            unchanged
   :5433  eg-osm-pg: Postgres 18 + PostGIS 3.6      /osm = one EBS volume tagged Role=osm (650 GB gp3, 12,000 IOPS, 500 MB/s)
          database osm: osm_polygons, osm_lines, osm_points (all tags, jsonb), regions (the index's 590 regions)
          role osm_reader (read-only, 60 s timeout), password earthgrep/shared/OSM_READER_PASSWORD
```

Same tables and style as the MS2 Geo VM (`infra/geo/earthgrep-osm.lua`, `docs/ms2/geo.md`), so `osm_pg.py` works
unchanged. Differences: all 43 countries, `regions` holds the 590 regions of the index (`regions.sql`;
`searchable` = the 48 contiguous states + DC, so "CONUS" means what it did), and `--drop`: no middle tables and no
flat-node file, so no diff updates. We rebuild instead.

Readers: the App VMs (`infra/aws/app/vm/deploy-stack.sh` sets `EARTHGREP_OSM_BACKEND=postgis` and the DSN once the
secret exists) and Anthony's research VM (security group `eg-research`; the VM's role may read the reader password):

```bash
PW=$(aws secretsmanager get-secret-value --region us-west-2 --secret-id earthgrep/shared/OSM_READER_PASSWORD \
  --query SecretString --output text)
psql "postgresql://osm_reader:$PW@10.40.1.11:5433/osm" -c "SELECT count(*) FROM regions"   # 590
```

## Why this layout

| | |
|---|---|
| Import on the data box itself | 4 vCPU / 32 GB: the node cache does not fit, the import would take a day+ and slow the app's Postgres |
| Always-on OSM box | ~$470/month (rough) for read-only data that changes monthly |
| **Temporary import VM + volume swap** | ~$110/month (650 GB gp3 at 12,000 IOPS) + ~$15 per rebuild (rough); the app's Postgres is never touched |
| GeoParquet in S3 + DuckDB | seconds per query over S3; fine for batch jobs, too slow for the agent |

Sizes: the 24 Geofabrik extracts in `extracts.txt` are ~45 GB. Scaled from the US import (12.2 GB extract → 84 GB of
tables and indexes), we estimated ~330 GB. The first full build (28 Oct, 6 h 28 min) gave 378 GB on disk (osm_polygons
440 M rows / 208 GB, osm_lines 223 M / 92 GB, osm_points 214 M / 52 GB) but peaked at 576 GB while osm2pgsql clustered the
tables with the middle tables still there. So Postgres builds on the import VM's scratch disk (1 TB, deleted with the
VM) and only the finished database is copied onto the kept volume: 650 GB (380 GB on 1 Nov, growing ~25 GB a month). A golf-course query for one region (DE-BY) takes ~3 s.

## Rebuild (also the first build)

Once: the regions file with names, ids checked against the index's region files, at `s3://earthgrep-data-…/osm/regions.parquet`:

```bash
uv run python -m earthgrep_index.clusters.regionsets americas-europe regions.parquet   # 590 regions, 43 countries
aws s3 cp regions.parquet s3://earthgrep-data-094028239533-usw2/osm/regions.parquet
```

From the Mac (`aws login --profile earthgrep-mgmt` first); the job runs on the data box with its role:

```bash
infra/aws/ops/run.sh infra/aws/osm/osm-rebuild.sh --test     # Uruguay only, small VM, ~$1: tests every step
infra/aws/ops/run.sh infra/aws/osm/osm-rebuild.sh --install-timer   # all 43 countries + monthly timer
infra/aws/ops/run.sh status osm-rebuild
```

1. The data box fetches the repo (`--ref`, default `origin/main`) and uploads the kit (`build.sh`, `extracts.txt`,
   `regions.sql`, `infra/geo/{Dockerfile,earthgrep-osm.lua,indexes.sql,roles.sql}`, `regions.parquet`) to
   `s3://earthgrep-data-…/osm/<build>/kit/`.
2. It creates a gp3 volume (`Role=osm`, 16,000 IOPS while building) and starts **eg-osm-build** (r7i.8xlarge,
   32 vCPU / 256 GB, Amazon Linux 2023, 1 TB scratch disk, role `eg-osm-build`, no inbound) and attaches the volume.
3. `build.sh` on the VM: download + md5 → `osmium merge` → osm2pgsql flex `--slim --drop` → GIN and key indexes →
   regions → `osm_reader` → VACUUM ANALYZE → a timed query as `osm_reader` → clean stop (all on scratch) → copy the
   database onto the volume → `osm/<build>/DONE`
   (`report.json`: sources, md5s, table sizes, phase times). The VM then powers off and **terminates itself**.
   On failure it writes `FAILED`, and the data box terminates the VM and deletes the new volume.
4. The data box sets the volume to serving speed (12,000 IOPS, 500 MB/s), stops `eg-osm-pg`, detaches the old volume,
   attaches and mounts the new one at `/osm` (fstab `LABEL=egosm`), starts `eg-osm-pg` and checks it as `osm_reader`
   (590 regions, polygons present). OK → old volume deleted. Not OK → swapped back, new volume tagged `failed-check`.
   During the swap (about a minute) `osm_find` falls back to Overpass on its own.

The merged extract of the newest two full builds stays in `osm/<build>/merged.osm.pbf` (~45 GB each, ~$1/month).
Logs: `s3://earthgrep-ops-…/logs/osm/<build>-build.log` (VM, uploaded at every phase) and
`logs/data/jobs/osm-rebuild-*.log` (data box). Progress without the VM or the Mac: `osm/<build>/STATUS`, one line
(current phase, then DONE/FAILED, then LIVE or CHECK FAILED after the swap):

```bash
aws s3 cp s3://earthgrep-data-094028239533-usw2/osm/<build>/STATUS -
```

The extracts are from different days, so the merge holds two versions of objects edited in between;
`osmium time-filter` keeps the newest, and `osmium fileinfo -e` checks the result before the import.

`--install-timer` adds `eg-osm-rebuild.timer` on the data box: a full rebuild from `origin/main` at 03:00 UTC on the
1st of each month (22:00/23:00 Boston time the evening before).

## Scope tables and PAD-US

For `set_polygon` (search agent v2, P23; read by `earthgrep_tools.scope_osm`, P24) the database also holds:

| table / index | what | from |
|---|---|---|
| `regions_parts` (region, country, geom) | the 590 regions cut into pieces of at most 256 vertices | `scopes.sql` |
| `padus` (unit_nm, des_tp, mang_name, own_name, state_nm, feat_class, ..., geom EPSG:4326) | USGS PAD-US 4.1 Combined layer, one row per record (fee, designation, easement, proclamation, marine overlap; the resolver unions) | `padus.sh` + `padus.sql` |
| `*_boundary_x`, `*_military_x`, `*_place_x` | partial key indexes like the others in `indexes.sql` | `indexes.sql` |

`state_nm` holds two-letter codes (`UT`), `des_tp` the designation (`NP` national park, `NF` national forest, `WA`
wilderness, `NWR`, `NM`, `SP`), `mang_name` the manager (`NPS`, `USFS`, `BLM`). PAD-US is public domain; the zip
is kept at `s3://earthgrep-data-094028239533-usw2/osm/padus/4.1/` after the first download from ScienceBase.

Every rebuild makes them (`build.sh` phases `indexes`, `scopes`, `padus`). To add them to the live database once,
without a rebuild (a detached job on the data box, about an hour, mostly the PAD-US load):

```bash
infra/aws/ops/run.sh infra/aws/osm/scopes-apply.sh            # regions_parts + PAD-US
infra/aws/ops/run.sh status scopes-apply
```

Options: `--no-padus`, `--padus-only`, `--ref <git ref>`, `--key-indexes` (also the three key indexes on
`osm_polygons`: full scans of the largest table, so off by default; the next rebuild adds them anyway). Both tables
are built in schema `scopes_build` and swapped in at the end, so readers never see a half-built table.

## US energy assets (show's energy filter)

For `show` with an energy filter ("solar farms over 50 MW built after 2020"; `earthgrep_tools.energy`,
`docs/ms5/energy-capacity.md`) the database also holds, US only, about 115 MB:

| table | what | from |
|---|---|---|
| `energy_assets` | 20,837 EIA-860M plant x category rows (operating, planned, retired): MW, MWh, build year, footprint (USPVDB, OSM, turbine hull), acres, length x width | `energy.sh` + `energy.sql` |
| `energy_osm_extra` | OSM power plants matching no EIA plant (mostly under 1 MW): MW from the tag or, for solar, estimated from the outline | `energy.sql` |
| `energy_query` | both, one column set, gist-indexed: what the agent's lookup reads (one query per show) | `energy.sql` |
| `energy_turbines`, `energy_state_totals` | USWTDB turbines; rooftop solar and home batteries per state (EIA-861M, totals only) | `energy.sh` |

`energy_us.gpkg` comes from public EIA/USGS files (`energy_fetch.sh`, then `energy_build.py`, about 5 minutes) and
is kept at `s3://earthgrep-data-094028239533-usw2/osm/energy/2026-12/`. Every rebuild loads it (`build.sh` phase
`energy`, skipped with a log line when the file is not there). To add it to the live database once:

```bash
infra/aws/ops/run.sh infra/aws/osm/energy-apply.sh            # about a minute; --ref, --version
infra/aws/ops/run.sh status energy-apply
```

Built in schema `energy_build` and swapped in at the end. Without these tables `show` still works: an energy filter
then answers with a warning and shows the results without capacities.

## Diff updates (not used)

OSM publishes minutely/hourly/daily change files. Applying them (`osm2pgsql-replication`) needs the middle tables and
the flat-node file (~300 GB more for our area) and one replication stream; our area is a merge of 24 Geofabrik
extracts, each with its own stream. Monthly data is fine for seeds and scope regions, so we rebuild.

## Licence

"© OpenStreetMap contributors" (ODbL 1.0) wherever OSM data or anything derived from it is shown.
