# Geo VM: PostGIS with all of US OpenStreetMap (`eg-geo`)

Built on the night of 20 Oct 2026 (UTC). Goal: `earthgrep_tools.osm_find` answers from our own database (0.07–0.4 s
warm, a few seconds cold) instead of the public Overpass servers (20–60 s per state query, frequent 429/504, CONUS-wide
queries impossible). The App VMs are **not** switched over yet. The PostGIS backend is in the code, behind
`EARTHGREP_OSM_BACKEND` (default `overpass`), and [Connect](#connect-tomorrows-step) is one script.

```
        eg-app-1 (10.128.0.6)      eg-app-2 (10.128.0.7)
        agents: earthgrep_tools.osm_find
                 │ VPC only: tcp 5432, firewall eg-allow-app-to-geo (tag eg-app → tag eg-geo)
                 │ pg_hba: osm_reader from these two IPs only (scram-sha-256)
                 ▼
        eg-geo (n2d-standard-8, 10.128.0.8)     profile geo: postgis (PostgreSQL 18 + PostGIS 3.6)
        /mnt/geo = eg-geo-data, 500 GB pd-ssd (persistent, survives stop/start and VM deletion)
          pg/     database `osm`: osm_polygons, osm_points, osm_lines, regions (+ osm2pgsql middle tables)
          flat/   osm2pgsql flat-node file (node locations, for updates)
          osm/    the Geofabrik extract, also in gs://earthgrep-dev-layers/osm/us-20261018/
```

eg-core is not involved: OSM lives on its own VM so imports and heavy spatial queries never compete with search.

## What is in the database

Source: Geofabrik `us-latest.osm.pbf` = `us-261018.osm.pbf` (snapshot 2026-10-18, replication timestamp
2026-10-18T20:25:06Z, sequence 2416), 12,214,846,877 bytes, md5 `d6b9113b34a07033373acccda7f23024`, checked against
Geofabrik's `.md5`. Copy plus `manifest.json` (source URL, date, md5, size, osm2pgsql version, sha256 of the style
file, repo commit) in `gs://earthgrep-dev-layers/osm/us-20261018/`. All 50 states, DC and Puerto Rico.

Imported with osm2pgsql 2.1.1 (Debian trixie, image `infra/geo/Dockerfile`), flex output, style
[`infra/geo/earthgrep-osm.lua`](../../infra/geo/earthgrep-osm.lua). **Every tag is kept** (jsonb), WGS84 (EPSG:4326):

| Table | What | Columns |
|---|---|---|
| `osm_polygons` | closed ways that are areas, and multipolygon + boundary relations | `osm_type` ('W'/'R'), `osm_id`, `name`, `tags` jsonb, `geom` MultiPolygon, `area_m2` (spheroid, full outline) |
| `osm_points` | every tagged node (wind turbines, towers, peaks, … are usually nodes) | `osm_type` ('N'), `osm_id`, `name`, `tags`, `geom` Point |
| `osm_lines` | every other tagged way (runways, dams, power lines, roads, rivers, …) | `osm_type` ('W'), `osm_id`, `name`, `tags`, `geom` LineString |
| `regions` | Census 2024 states `cb_2024_us_state_5m` (the file the index shards by) | `id` ('US-MA'), `name`, `searchable` (CONUS + DC), `geom` MultiPolygon |

A closed way counts as an area unless `area=no` or its tags are linear (highway, barrier, railway, waterways other
than riverbank/dock/boatyard/dam, natural=coastline/cliff/ridge/tree_row, power=line, man_made=embankment/pipeline/…,
aeroway=runway/taxiway; `area=yes` always wins). Untagged objects and other relation types (routes, sites) are not
stored. `osm_lines` was not in the plan; `osm_find`'s Overpass backend returns open ways as `kind="line"`, and
runways and dams are lines in OSM, so leaving them out would have changed results.

Indexes: GiST on every `geom` (osm2pgsql), btree on (`osm_type`, `osm_id`) (osm2pgsql, slim mode), GIN
`jsonb_path_ops` on every `tags` ([`infra/geo/indexes.sql`](../../infra/geo/indexes.sql)), GiST on `regions.geom`.
Tables are clustered by geometry (osm2pgsql default).

| Table | Rows | Data | Indexes | Total |
|---|---|---|---|---|
| `osm_polygons` | 98,453,326 (97,566,570 ways, 886,756 relations) | 36 GB | 8.3 GB | 45 GB |
| `osm_lines` | 62,620,026 | 22 GB | 5.5 GB | 28 GB |
| `osm_points` | 48,070,430 | 7.3 GB | 4.0 GB | 11 GB |
| `regions` | 56 (49 searchable) | 1.6 MB | | |
| middle `planet_osm_ways` / `planet_osm_rels` | 162,299,189 / 1,623,456 (estimates) | 38 GB / 0.6 GB | 9.2 GB / 0.5 GB | 47 GB / 1.2 GB |
| **database `osm`** | | | | **132 GB** |

GIN `jsonb_path_ops` sizes: polygons 1.4 GB, lines 1.1 GB, points 0.7 GB. The data disk holds the database
(`/mnt/geo/pg`, 152 GB with WAL and catalogs), the flat-node file (107 GB) and the extract (12 GB): **270 of 492 GB,
55 %**. Exact counts: `docs/ms2/logs/geo-verify.txt` (run 2).

The `postgis/postgis` image also creates the extensions `postgis_topology`, `fuzzystrmatch` and
`postgis_tiger_geocoder` in the database. Their tables (`tiger.*`, `pagc_*`, …) are empty and unused.

## Import timings

| Phase | Time | Notes |
|---|---|---|
| download from Geofabrik | 16 min 20 s | 12.2 GB, ~12.5 MB/s; md5 37 s |
| copy to `gs://…/osm/us-20261018/` + manifest | 1 min 59 s | |
| osm2pgsql (total) | **1 h 54 min 55 s** | 07:18–09:13 UTC |
| · nodes | 31 min 57 s | 1,604,043,452 nodes, 837k/s; bound by writing the 107 GB flat-node file |
| · ways | 31 min 12 s | 162,494,297 ways, 87k/s, node locations from the RAM cache |
| · relations | 18 min 4 s | 1,621,739 relations |
| · clustering by geometry, GiST, id and middle indexes | 33 min 41 s | in parallel per table |
| GIN indexes on `tags` (3) | 3 min 49 s | 1 min 55 s / 35 s / 1 min 19 s, parallel build (PostgreSQL 18) |
| `regions` | 2 s | |
| `VACUUM ANALYZE` | 9 min 21 s | |
| partial key indexes (21) | 12 min 29 s | 0.8 GB in total (523 MB: `building` on polygons); added after the measurement below |
| **osm2pgsql start → serving** | **2 h 8 min**, 2 h 21 min with the key indexes | 07:18:19–09:26:39 UTC (+ 09:34–09:47) |

Import settings (`infra/geo/pg-import.conf`: shared_buffers 2 GB, maintenance_work_mem 8 GB, wal_level minimal,
synchronous_commit off, max_wal_size 20 GB, …) were switched back to the serving settings (`pg-serving.conf`:
shared_buffers 8 GB, effective_cache_size 22 GB, work_mem 64 MB, random_page_cost 1.1, 4 workers per gather) by the
last phase. Both are `ALTER SYSTEM` profiles; `infra/geo/pg-tune.sh serving|import` switches between them.

**First attempt, aborted.** osm2pgsql with `--flat-nodes` and `--cache 0` (the usual planet advice) processed ways at
**3.3k/s**: every node lookup was a random 4 KB read from the 107 GB flat-node file, pinned at pd-ssd's 15k read
IOPS (~12 h for the US). The osm2pgsql 2.1.1 source checks the in-memory cache before the flat-node file
(`middle-pgsql.cpp`, `get_node_location`), so the restart used `--cache` = 70 % of RAM (22,461 MB) on top of the flat
file. All 1.6 billion node locations fit in ~11 GB, and ways ran at 87k/s.

## Query timings (on eg-geo, as `osm_reader`, through `osm_find`)

`infra/geo/verify.sh` runs `infra/geo/verify.py` in a throwaway uv container on the VM. Every query goes through
`earthgrep_tools.osm_find` with `EARTHGREP_OSM_BACKEND=postgis` (network round trip to 127.0.0.1, sampling, outline
simplification included), limit 50. "Cold" = first run after dropping the page cache and restarting PostGIS.

| Query | Total | Cold | Warm (runs 2–3) | Public Overpass (laptop, same night) |
|---|---|---|---|---|
| golf courses (`leisure=golf_course`) in US-MA | 359 | 4.5 s | 0.33 s | 57 s (360) |
| solar plants (`power=plant,plant:source=solar`) in US-TX | 312 | 1.8 s | 0.07 s | 39 s (312) |
| quarries (`landuse=quarry`) across CONUS, **complete** | 45,888 | 2.8 s | 0.34–0.39 s | not possible in one query (3 sampled 5° boxes, `complete=False`) |
| random sample: wind turbines (`power=generator,generator:source=wind`) across CONUS, LIMIT 50 | 77,342 | 0.8 s | 0.38–0.41 s | not possible in one query |
| bare key: any `leisure` in US-MA (after the key indexes) | 58,035 | 10.4 s (first run) | 1.5–1.6 s | not measured |

Above 20,000 matches the sample comes from 20,000 matches taken in a seeded hash order. `total` stays exact, and
the result notes it. 45 of the 50 sampled wind turbines are nodes (`kind="point"`). The other 5 are tiny closed ways
(turbine bases, 2–560 m²).

**Partial key indexes.** `k=v` uses the GIN index, but a bare key (`leisure`, `power=*`) becomes `tags ? 'k'`,
which `jsonb_path_ops` cannot answer. `leisure` in the MA bbox took **86.7 s** (GiST scan of 5 M polygons). With a
partial index `((tags->>'leisure')) WHERE tags ? 'leisure'` (13 MB, 71 s to build) it takes **0.70 s**; `k=v` is
unchanged at 37–58 ms (`docs/ms2/logs/geo-key-indexes.txt`). So `indexes.sql` now builds such an index for
leisure, landuse, amenity, power, man_made, natural and building on all three tables, and regex filters add
`tags ? 'k'` so they can use them too.

## Compared with public Overpass

State totals with the same `osm_find` semantics (bbox query, then centre in the state outline): public Overpass from a
laptop at 07:12 UTC (`docs/ms2/logs/geo-compare-overpass.txt`) and PostGIS on eg-geo at 09:28 UTC
(`geo-compare-postgis.txt`).

| Query | Overpass (live data) | PostGIS (snapshot 18 Oct 20:25 UTC) | Overpass time | PostGIS time (cold / warm) |
|---|---|---|---|---|
| golf courses, US-RI | 56 | 56 | 23.6 s | 1.4 s / 0.3 s |
| golf courses, US-MA | 360 (2 nodes, 292 ways, 66 relations) | 359 (2 / 292 / 65) | 56.8 s | 0.6 s / 0.4 s |
| quarries, US-PA | 855 (477 ways, 23 relations) | 854 (476 / 24) | 58.5 s | 6.6 s / 0.4 s |
| solar plants, US-TX | 312 | 312 | 39.0 s | 0.2 s / 0.1 s |

The counts differ by at most one object, consistent with edits made between the Geofabrik snapshot and the live
Overpass data. For Rhode Island, the offline equivalence test gets identical sets.

## Security

- **Network:** PostGIS publishes 5432 on the internal IP and on 127.0.0.1 only. The firewall rule `eg-allow-app-to-geo`
  admits tcp:5432 from tag `eg-app` to tag `eg-geo`; inbound from the internet is IAP SSH only (`eg-allow-iap-ssh`,
  35.235.240.0/20, all VMs). The VM's ephemeral external IP serves outbound traffic only (apt, Docker Hub, Geofabrik).
  `default-allow-internal` (10.128.0.0/9) still exists, so `pg_hba.conf` and the passwords are the real guard inside
  the VPC (as on eg-core).
- **pg_hba.conf** (generated by `infra/gcp/vm/deploy-vm.sh` from `APP_VM_IPS` in `infra/gcp/config.sh`):
  `osm_reader` from 10.128.0.6/32 and 10.128.0.7/32; everything else only from the VM (socket, 127.0.0.1, Docker
  networks). Only database `osm` is reachable.
- **Roles** ([`infra/geo/roles.sql`](../../infra/geo/roles.sql)): `osm_admin` = superuser and owner, from the VM
  only; `osm_reader` = CONNECT + SELECT, `default_transaction_read_only = on`, `statement_timeout = 60s`,
  40 connections. Default privileges give it SELECT on tables osm2pgsql recreates.
- **Secrets:** `OSM_ADMIN_PASSWORD` and `OSM_READER_PASSWORD` are 32 random bytes generated on the VM into
  `/opt/earthgrep/.env` (root, 600) by `deploy-vm.sh`; never printed or in git. `connect-geo.sh` builds the reader's
  DSN on eg-geo and pipes it VM → VM.
- **Service account** `eg-geo-sa`: bucket read; create objects only under `osm/` (IAM condition, as eg-core's
  `backups/`); logging + monitoring writer.

Checked on the VM (`docs/ms2/logs/geo-verify.txt`) and from outside (`geo-external-port.txt`):

- `osm_reader` reads (`default_transaction_read_only=on`, `statement_timeout=1min`); CREATE TABLE, DELETE and
  CREATE SCHEMA fail ("read-only transaction"). With read-only switched off for the session, UPDATE, CREATE TABLE
  and DROP TABLE still fail on the grants ("permission denied" / "must be owner"; run 3 in `geo-verify.txt`);
- 5432 listens on `10.128.0.8` and `127.0.0.1` only (`ss -ltnp`);
- from a laptop, tcp 5432 and 22 to the external IP `136.114.214.112` time out (firewall).

Not tested: a connection from an App VM (the App VMs were off limits tonight). `connect-geo.sh`'s smoke query is that
test.

## Costs

| | $/h | $/day |
|---|---|---|
| `eg-geo` n2d-standard-8 (8 × 0.0275 + 32 GB × 0.00369) | 0.338 | 8.11 |
| `eg-geo-data` 500 GB pd-ssd ($0.17/GiB-month) | 0.116 | 2.79 |
| 50 GB pd-balanced boot disk ($0.10/GiB-month) | 0.007 | 0.16 |
| ephemeral external IPv4 | 0.005 | 0.12 |
| **Total** | **≈ 0.466** | **≈ 11.2** |
| `gs://…/osm/us-20261018/` (11.4 GiB Standard, $0.020/GiB-month) | | 0.008 |

List prices for us-central1 from the Cloud Billing catalog (20 Oct 2026). N2D gets sustained-use discounts over a
month. Stopping the VM leaves the two disks: ≈ $2.95/day. The whole serving setup (eg-core + 2 App VMs + eg-geo)
is now ≈ $25.4/day.

Quota: the regional `SSD_TOTAL_GB` was 300 GB (140 in use by the three serving boot disks), too small for the 500 GB
pd-ssd. A quota preference `eg-geo-ssd-us-central1` (300 → 1,000 GB, justification "PostGIS OpenStreetMap database
for Earthgrep") was filed on 20 Oct 06:27 UTC with Linus's OK and granted automatically within seconds.

## Connect (tomorrow's step)

Prerequisite: the branch deployed to the App VMs contains `src/tools/earthgrep_tools/osm_pg.py`, i.e. this PR merged
into `milestone2` (the agent code, PR #17, is there already).

```bash
infra/gcp/connect-geo.sh milestone2
```

1. builds `EARTHGREP_OSM_DSN` (`postgresql://osm_reader:…@10.128.0.8:5432/osm?connect_timeout=5&…`) on eg-geo from its
   `.env` and pipes it into `/opt/earthgrep/.env` on eg-app-1 and eg-app-2 (never printed);
2. sets `EARTHGREP_OSM_BACKEND=postgis` there;
3. redeploys both App VMs on the branch (`infra/gcp/deploy.sh eg-app-N milestone2`: pull, build, up);
4. runs `osm_find(["leisure=golf_course"], region="US-MA", limit=3)` in each `agents` container and fails unless both
   answer with `backend=postgis` and no fallback.

**Rollback** (no build, ~1 min):

```bash
infra/gcp/connect-geo.sh --rollback      # EARTHGREP_OSM_BACKEND=overpass on both App VMs, deploy-vm.sh --up, smoke
```

Even without a rollback the agents keep working when eg-geo is down: `osm_find` falls back to Overpass
when PostGIS is unreachable, and the result says so (`result.fallback`, and `summary()` ends with
"[PostGIS unavailable, answered by Overpass]").

## The PostGIS backend of `osm_find`

[`src/tools/earthgrep_tools/osm_pg.py`](../../src/tools/earthgrep_tools/osm_pg.py). Same signature and
`OsmFindResult` as the Overpass backend; the result gains `backend` ("overpass" | "postgis") and `fallback`.

| | |
|---|---|
| Settings | `EARTHGREP_OSM_BACKEND` = `overpass` (default) or `postgis`; `EARTHGREP_OSM_DSN` (secret, `SecretStr`); `EARTHGREP_TOOLS_OSM_PG_TIMEOUT_S` (20), `…_OSM_PG_CONNECT_TIMEOUT_S` (5), `…_OSM_PG_MAX_CANDIDATES` (20,000); `…_OSM_PG_COUNT_TIMEOUT_S` (0 = off; since Dec 2026, see Sampling) |
| Tag filters | the same syntax; `k=v` → `tags @> '{"k":"v"}'` (GIN), `k` → `tags ? 'k'`, `k=a\|b` → either containment, `k~re` → `tags ? 'k' AND tags->>'k' ~ re`, `k!=v`/`k!~re` also match objects without the key (as in Overpass). Values are SQL literals. |
| Areas | as in Overpass: state = centre (node, or bbox centre of a way/relation) inside the state outline; bbox = outline touches it; CONUS = centre in one of the 49 searchable regions, **in one query** (Overpass can only sample 3 boxes) |
| Sampling | step 1: ids + centres of up to 20,000 matches in a seeded hash order with the exact total; step 2: `osm._sample` (ways/relations first, seeded), then tags + outlines of the sample only, simplified to ≤ 200 vertices (`osm.simplify_to`). If step 1 runs past the timeout (millions of matches), it is repeated without counting: `complete=False`, `total` is a lower bound. Counting sorts every match, so `…_OSM_PG_COUNT_TIMEOUT_S` > 0 gives the counted query only that long, so a common tag over a large area moves on to the uncounted query sooner; off by default. |
| Fallback | no DSN, connection refused or timed out, or no OSM tables → Overpass, with `fallback` set and a note. A query error or timeout after connecting is a `ToolError` (the agent sees it). |
| `kind` | `polygon` (osm_polygons, with outline and `area_m2`), `line` (osm_lines, no outline, as in Overpass), `point` (nodes) |

Tests ([`src/tools/tests/test_osm_pg.py`](../../src/tools/tests/test_osm_pg.py)): SQL translation, settings and
the fallback run everywhere (CI). The `postgis`-marked tests need a local database:

```bash
src/tools/tests/postgis_ri.sh       # docker: PostGIS + Rhode Island with the VM's style, indexes, regions, roles (~40 s)
EARTHGREP_TEST_OSM_DSN=postgresql://osm_reader:dev-only-reader@127.0.0.1:5433/osm uv run pytest src/tools -m postgis
```

They cover polygons, points (wind turbines), lines (runways), `a|b`, regex, bbox, CONUS, sampling of 260k buildings,
the timeout error, the read-only role, and **equivalence**: golf courses in RI from both backends (the Overpass answer
recorded on 20 Oct, the Geofabrik RI extract of 20 Oct) share > 90 % of their `osm_id`s, totals within 5 %, areas
within 1 %. Measured: the same 56 golf courses (56 shared `osm_id`s, Jaccard 1.000), equal totals, areas
0.14–0.15 % apart (spheroid in PostGIS vs ellipsoid in pyproj).

## Updating the data later

The middle tables and the flat-node file are kept (no `--drop`), and the extract carries Geofabrik's replication
URL and sequence, so either works:

- **Weekly re-import** (simplest, ~2.5 h with everything above): delete `/mnt/geo/logs/phases/`,
  `/mnt/geo/osm/EXTRACT` (the cached dated name) and the old extract, then run
  `sudo systemd-run --unit eg-osm-import --collect /opt/earthgrep/repo/infra/geo/import.sh`.
  osm2pgsql `--create` replaces the tables, so `osm_find` sees a half-built database while it runs. To avoid that,
  import into a second schema and swap.
- **Daily diffs** with `osm2pgsql-replication` (in the osm-tools image):
  `docker compose run --rm osm-tools osm2pgsql-replication init -d osm -U osm_admin -H postgis --osm-file
  /mnt/geo/osm/us-261018.osm.pbf`, then `... update -d osm ... -- --flat-nodes /mnt/geo/flat/nodes.bin --cache 20000
  --output flex --style /geo/earthgrep-osm.lua` from a systemd timer. Not tried yet. The GIN indexes slow
  updates down somewhat.

## Files

```
infra/gcp/{config,iam,firewall,create,destroy}.sh   eg-geo role: VM, data disk, SA, firewall (destroy.sh only prints)
infra/gcp/startup-geo.sh       boot: Docker, deploy key, mount eg-geo-data on /mnt/geo (mkfs only if empty), PostGIS
infra/gcp/vm/deploy-vm.sh      role geo: .env (generated passwords), pg_hba.conf, `up postgis`, roles.sql
infra/gcp/connect-geo.sh       App VMs → PostGIS (prepared; not run yet) and --rollback
infra/compose/geo.yml          VM overlay: data on /mnt/geo/pg, ports on internal IP + 127.0.0.1, pg_hba
infra/geo/Dockerfile           osm-tools: osm2pgsql 2.1.1, osm2pgsql-replication, osmium, ogr2ogr, psql
infra/geo/earthgrep-osm.lua    flex style
infra/geo/import.sh            download → md5 → bucket + manifest → import settings → osm2pgsql → GIN → regions
                               → VACUUM ANALYZE → serving settings → sizes; resumable, logs per phase
infra/geo/pg-{import,serving}.conf, pg-tune.sh   PostgreSQL settings (ALTER SYSTEM), import vs serving
infra/geo/{indexes,regions,roles}.sql
infra/geo/verify.sh, verify.py, compare.py        the checks below (docs/ms2/logs/geo-*.txt)
src/tools/earthgrep_tools/osm_pg.py               the PostGIS backend
src/tools/tests/postgis_ri.sh, test_osm_pg.py     local RI database + tests
```

Logs: `docs/ms2/logs/geo-import.txt` (phases, osm2pgsql summary), `geo-verify.txt` (counts, sizes, roles, sockets,
timed queries), `geo-compare-overpass.txt` / `geo-compare-postgis.txt`, `geo-external-port.txt`.

## Deviations from the plan, and open points

Deviations:

1. **Quota.** The 500 GB pd-ssd did not fit the regional SSD quota (300 GB, 140 used). With Linus's OK, a quota
   increase to 1,000 GB was filed and granted automatically; the disk is as planned.
2. **Versions.** `postgis/postgis:18-3.6` (current stable; 16-3.4 was the plan's floor), osm2pgsql 2.1.1 from Debian
   trixie in its own image (Ubuntu 24.04 only has 1.11). The postgis image has no arm64 build, so compose pins
   `platform: linux/amd64` (Apple-silicon laptops emulate it; the VM is amd64).
3. **A third table, `osm_lines`.** Open ways (runways, dams, …) are part of `osm_find` results today.
4. **Node cache.** The plan's flat-node file is kept, plus a 22 GB RAM cache: the first attempt with `--cache 0` was
   IOPS-bound (3.3k ways/s) and was restarted after 8 minutes.
5. **Regions.** `cb_2024_us_state_5m` (1:5,000,000), the file the index shards by and `earthgrep_tools.states`
   ships, not a finer Census file, so `region` means the same thing everywhere.
6. **Key indexes.** Built for all 7 keys on all 3 tables, after the measurement showed 124× for bare-key filters.
   Partial (`WHERE tags ? 'k'`) rather than plain expression indexes: 13 MB instead of an index over every row.
7. **Manifest.** Built from the PBF header (`osmium fileinfo` without `-e`), which has everything the manifest needs.
   The first upload attempts failed on a SIGPIPE in the script (fixed); the upload itself took 2 min.
8. **Extra extensions.** The postgis image also installs topology, fuzzystrmatch and the tiger geocoder (empty
   tables) in `osm`.
9. **CI.** A new job builds the RI PostGIS (`postgis_ri.sh`) and runs the `postgis` tests on every PR.
10. **Smoke query** of `connect-geo.sh`: `earthgrep_tools.osm_find` inside the `agents` container, not a full agent job.

Open questions for Linus:

- **Keep the middle tables and the flat-node file** (155 GB, needed for `osm2pgsql-replication` diffs) or drop them
  (`--drop`, weekly re-import only)? pd-ssd cannot shrink, so dropping saves nothing until the disk is recreated.
- **Updates:** weekly re-import (2.5 h, tables half-built while it runs unless imported into a second schema)
  or daily replication diffs (not tried yet)?
- **Run 24/7?** eg-geo costs ≈ $11.2/day; stopped, ≈ $2.95/day (disks). Everything lives on the persistent disk and
  `startup-geo.sh` remounts it by UUID, but a stop/start has not been tried yet. Is the VM needed outside demo and
  agent-test times?
- `default-allow-internal` (all ports inside the VPC) still exists, as for eg-core: pg_hba and passwords are the
  real guard. Narrow it?
- Drop the unused tiger-geocoder extensions from `osm`?
