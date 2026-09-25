# Speed plan: from one-hour laptop runs to second-scale queries

Status 24 Sep 2026, written after test 6 (airports, contiguous US, 64 minutes on a laptop).

## Why a run takes an hour today

Every test so far reads the AlphaEarth COGs from the Source Cooperative HTTPS mirror at query time.
The compute is negligible; the time is the download.

| step | cost per 82 km tile | contiguous US (1,532 tiles) |
|---|---|---|
| open COG + read the 1/8 overview (80 m, 1024×1024×64 int8 = 64 MB) over HTTPS | 5–7 s alone, ~2.5 s with 3 parallel readers | **~65 min** |
| dot product 1M × 64, object ranking | < 0.2 s | ~4 min |

So a query re-downloads ~100 GB every time. That is the only thing to fix.

## Path A: still free, 50× faster — pool once, keep it on disk

Do the download once and keep the pooled layer; every later query is a local read.

| layer | cells (CONUS) | size int8 | one-time build | query time (numpy, laptop SSD) |
|---|---|---|---|---|
| 80 m (1/8 overview, what we use now) | 1.34 B | 86 GB | 65 min | ~1 min (disk-bound, memory-mapped) |
| 160 m (1/16 overview) | 335 M | 21 GB | ~25 min (smaller reads) | ~10 s |
| 320 m (1/32 overview) | 84 M | 5.4 GB | ~15 min | **< 1 s, fits in RAM** |

Notes
- The overviews are valid re-normalised means (dataset README), so no pooling code is needed: read overview level k and store it.
- Storage format: one `int8` array per UTM zone + a small index (`zone, row, col → lat/lon`), memory-mapped `.npy` or Zarr; DVC-tracked.
- Query flow: 320 m layer in RAM answers first (< 1 s), the top regions are refined on the 80 m layer from disk (seconds), 10 m only for outlines.
- This is exactly the ingest → coarse-to-fine design in `docs/CONTEXT.md` §5; it needs no cloud account.
- Laptop cost: 100–120 GB of disk for one year at 80 m + 320 m. Teammates can share the pooled files via the team GCS bucket (below) instead of rebuilding.

## Path B: paid, a shared queryable index for the team (~$100/month)

One GCE VM in `us-central1` that (1) builds the pooled layers by reading Google's bucket in-region, (2) holds the 320 m
layer in RAM and the 80/100 m layer on its disk, (3) serves queries through the FastAPI service. Laptops query the VM.

| item | choice | monthly cost (on-demand, us-central1, Sep 2026 list prices, approx.) |
|---|---|---|
| VM | `e2-standard-4` (4 vCPU, 16 GB) for serving; `e2-standard-8` (32 GB) if two years of 100 m should be in page cache | ~$100 running 24/7; ~$50 if switched off nights/weekends (`gcloud compute instances stop`) |
| disk | 500 GB `pd-balanced` | ~$50 |
| bucket | 300–500 GB Standard for pooled layers, labels, DVC remote | ~$6–12 |
| reading the source COGs | Google's bucket is requester-pays; reads from a VM in the same region are ~free (no egress), a few dollars for operations | ~$0–30 one-off |
| **total** | | **~$100–160/month at 24/7, ~$60–110 with the VM stopped when idle** |

Course credits and free-trial credits cover this; the VM is also the batch box for OSM processing and probe scoring.

### What changes in the code
1. `ingest` job (new, containerised): for each tile, read overview levels 8 and 32 from `gs://alphaearth_foundations/...` with
   `rasterio` + `GS_...` credentials, write `layers/{year}/l80/{zone}.npy` and `layers/{year}/l320/{zone}.npy` (int8) plus the cell index to the bucket
   and to the VM disk. With 16 parallel readers in-region this is well under an hour per year.
2. `aef.read_overview()` gets a sibling `aef.read_layer(zone, level)` that memory-maps the local `.npy`; the test scripts switch to it behind a flag.
3. `index` service: loads l320 into RAM at start (5.4 GB int8 → 22 GB float32, or keep int8 and de-quantise per chunk), answers
   `search/similar`, concept scoring and object ranking; refines on l80 from disk. This is the MS3 "index on a VM" deliverable.
4. Seeds/labels: the OSM extract (Geofabrik `us-latest.osm.pbf`, ~10 GB) lives on the VM disk and is filtered with `osmium` once, instead of Overpass at
   query time. Overpass proved unreliable under load (test 6); the main OSM API stays as the fallback for single outlines.

### Expected query times after the change
| query | today (laptop, HTTPS) | Path A (laptop, local disk) | Path B (VM) |
|---|---|---|---|
| test 6 (mean vector, whole US, objects) at 320 m | 65 min | < 1 s | < 1 s |
| same at 80 m | 65 min | ~1 min | ~20–40 s (disk) / seconds if cached in RAM |
| training a probe from OSM positives | minutes (Overpass) | seconds (local extract) | seconds |
| scoring a probe over the 100 m layer (51 GB) | not attempted | ~1–2 min | ~1 min, batch job |

## Order of work
1. Path A now: a 40-line script that stores the 80 m and 320 m overviews for the CONUS as `.npy` per zone (one-off 65 min run), and a
   loader; rerun test 6 from local files to confirm the seconds-scale numbers. Costs nothing, unblocks fast iteration for MS1/MS2.
2. Create the team GCP project, bucket and one VM; copy the pooled files there (or rebuild in-region); DVC remote on the bucket.
3. Turn the loader into the `index` service (MS3) and the one-off script into the `ingest` container (MS2).
