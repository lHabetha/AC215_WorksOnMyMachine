# data/

Local mirror of the team bucket layout (`docs/CONTEXT.md` §5.13). Git ignores everything here except this README, `sample/.gitkeep` and DVC pointer files (`*.dvc`).

```
data/
├── layers/{year}/l{level}/   # int8 embeddings per level (ingest)
├── index/{year}/l{level}/    # ANN index artifacts (index build)
├── labels/osm/{concept}/     # seed places (labels)
├── labels/{registry}/        # USPVDB, EIA-860, FAA, MSHA truth tables (labels)
├── concepts/{concept}/{v}/   # probe.json (probes)
├── runs/{run_id}/            # query and evaluation logs
├── cache/                    # aef_index.parquet (78 MB) and other downloads
└── sample/                   # small offline copy of the above for `docker compose up` and tests
```

`EARTHGREP_DATA_DIR` points components at this root (default `data`; `/data` in containers). `docker compose` mounts `data/sample` by default; set `EARTHGREP_HOST_DATA=./data` to use the full local data.

DVC: not initialised yet. The remote will be the team GCS bucket once it exists (`docs/CONTEXT.md` §13).

## Sources and attribution

| dataset | licence | attribution |
|---|---|---|
| AlphaEarth Satellite Embedding V1 | CC-BY 4.0 | "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind." |
| OpenStreetMap (Geofabrik) | ODbL | "(c) OpenStreetMap contributors" |
| USPVDB, EIA-860, FAA NASR, MSHA | US public data | cite per dataset (MS1 references) |
