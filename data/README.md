# data/

Git ignores everything here except this README and `sample/.gitkeep`. The data the MS2 system serves lives in the team
bucket `gs://earthgrep-dev-layers/`; nothing large is committed.

## Data versions used in MS2

| data | version | where | read by |
|---|---|---|---|
| AlphaEarth Foundations Satellite Embedding | V1, annual, 2024, 40 m (the COGs' 1/4 overview of the 10 m grid) | source `gs://alphaearth_foundations/satellite_embedding/v1/annual/2024/`, read anonymously over HTTPS | index build (`src/index`), `/v1/vectors` (`src/search`) |
| Cluster index | build `aef-v1-2024-l40-k65536-20261019T2342Z` (k-means k = 65,536, one file pair per state; sha256 of every file in its `manifest.json`) | `gs://earthgrep-dev-layers/index/l40-2024/<build_id>/`; local copy on eg-core | `src/search` ([`docs/ms2/index-build.md`](../docs/ms2/index-build.md), [`docs/ms2/model.md`](../docs/ms2/model.md)) |
| OpenStreetMap, all US | Geofabrik `us-261018.osm.pbf` (snapshot 18 Oct 2026; md5 and osm2pgsql version in its manifest) | `gs://earthgrep-dev-layers/osm/us-20261018/`; imported into PostGIS on eg-geo | `src/tools` `osm_find` ([`docs/ms2/geo.md`](../docs/ms2/geo.md)) |
| NAIP footprint index | 2018–2023, newest item per state + quarter quad (220,160 items) | `gs://earthgrep-dev-layers/imagery/naip-index/naip-2018-2023-20261020.parquet` | `src/tools` imagery ([`docs/ms2/imagery.md`](../docs/ms2/imagery.md)) |

**No DVC.** We decided against DVC for MS2 (ground truth decision 17): every artifact carries its version in its path
plus a `manifest.json`, the search service pins the index build (`EARTHGREP_INDEX_BUILD`, else the newest manifest),
and every query is logged in Postgres with what produced it: `query_runs` holds the index `build_id`, `layer`,
`code_version` and `models`; `agent_traces` holds the `prompt_version` and the full trace. That is what we need to reproduce an answer.

## Local layout

- `data/sample/` is what `make up`, `make e2e` and the tests mount. In git it is empty: the laptop stack runs with a
  fake agent and fake search, so it needs no data. `make sample` builds a small Rhode Island cluster index (k = 256)
  from public data into `data/sample/index` (needs network, a few minutes) if you want a real index locally.
- `EARTHGREP_DATA_DIR` points components at this root (default `data`; `/data` in containers). Set
  `EARTHGREP_HOST_DATA=./data` to mount the full local data instead of `data/sample`.

## Sources and attribution

| dataset | licence | attribution |
|---|---|---|
| AlphaEarth Satellite Embedding V1 | CC-BY 4.0 | "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." |
| OpenStreetMap (Geofabrik) | ODbL | "(c) OpenStreetMap contributors" |
| NAIP aerial imagery | public domain | USDA Farm Service Agency |
| USPVDB, EIA-860, FAA NASR, MSHA (MS1-era tests) | US public data | cite per dataset (MS1 references) |
