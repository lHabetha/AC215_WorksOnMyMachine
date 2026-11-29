# MassGIS imagery for the Massachusetts agent

All downloadable MassGIS aerial years (1990s to 2025, 960 GB as MassGIS delivers them, `years.txt`) for the second
agent, which only answers questions about Massachusetts. Source: MassGIS's public bucket
`download.massgis.digital.mass.gov` (us-east-1, no login). The 2019 to 2025 pages say "No restrictions apply to these
data." Attribution where shown: "MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts".

| Copy | Where | Why |
|---|---|---|
| Archive (durable) | `s3://earthgrep-data-094028239533-usw2/massgis/raw/<set>/`, Infrequent Access | the source for every refill; MassGIS can move or drop old years. Rough $12/month |
| Hot (fast reads) | `/mnt/index/massgis/raw/<set>/` on the search box's instance-store NVMe | Linus (24 Nov): S3 range reads are too slow for the agent's image reads |

Nothing here deletes anything, in S3 or on the NVMe.

## Start (from the Mac, once)

```bash
cd "$HOME/Documents/Master/Class/AC 215 Advanced Practical Data Science/Project/WorksOnMyMachine"
git checkout main && git pull
bash infra/aws/massgis/start.sh
```

`start.sh` applies the three role-policy changes in `infra/aws/iam.py` (targeted Pulumi: the data box may write
`massgis/` and read MassGIS's bucket; the search box and the App VMs may read `massgis/`), then starts job 1 only.
Job 2 runs on the current search box (Linus, 27 Nov), started by hand:
`EG_BOX=eg-search infra/aws/ops/run.sh infra/aws/massgis/to-nvme.sh` (started 27 Nov 5:42 PM ET).

1. `copy-raw.sh` on the data box: copies MassGIS -> `massgis/raw/`, newest year first, each file through the box
   (16 at a time); writes `massgis/raw/DONE` (files and bytes per set) at the end. A server-side copy fails here
   ("VPC endpoints do not support cross-region requests": the box reaches S3 through the VPC's S3 endpoint, MassGIS's
   bucket is in us-east-1), so the first run (26 Nov) wrote no DONE and to-nvme.sh waited. Found and rerun with the
   fix on 28 Nov (recluster runner steps `35-massgis-raw` to `37-massgis-raw`; 37 also skips the folder key `images/<set>/` in the listing). Data through the box costs at most
   about $45 (rough, NAT processing at $0.045/GB if the box goes out through a NAT gateway).
2. `to-nvme.sh` on the search box: waits for `DONE` and for the search box switch (`eg-switch`, history-sync) to
   finish, then copies set by set onto the NVMe. Before each set it checks
   that the free space left afterwards stays above the S3 mirror's remaining growth plus a reserve (500 GB by
   default) for the index, change-store rebuilds and the recluster. Without room it waits and checks every 10 min
   for up to 3 days, so it goes on by itself when another job frees space. Idle I/O priority, 300 MB/s cap.

Progress (Mac): `infra/aws/ops/run.sh status copy-raw` (later `EG_BOX=eg-search infra/aws/ops/run.sh status to-nvme`).
Full logs: `s3://earthgrep-ops-094028239533-usw2/logs/{data,search}/jobs/`.

## How the agent reads the NVMe copy

The search service indexes the zips under `/mnt/index/massgis/raw` (`EARTHGREP_MASSGIS_DIR`,
`infra/compose/aws-search.yml`; `src/search/earthgrep_search/massgis.py`) in a background thread, every 10 min, and
reads each JP2 in place through GDAL `/vsizip/` (no unzip, under 1 s per image). `POST /v1/massgis/chip` gives a JPEG
of a square around a point for one year; `GET /v1/massgis` and `/health` (`massgis`) list the sets and their state.
The agent's `massgis_look` asks it first and falls back to MassGIS's web tiles on a 404 or an error. The box reads
the JP2 sets (2025, 2023, 2021, 2019, 2013/14, 2005); the MrSID sets (2008/09, 2001, 1990s) have no GDAL driver
here and always come from the web tiles. The tile index (`massgis/index/<set>.json`) is a cache: the search image runs
as uid 10001, so `vm/deploy-search.sh` creates that folder and gives it to 10001; if it cannot be written the index
stays in memory (28 Nov 2026: a root-owned folder made every indexing round fail and start again). Tiles are served
while a set is still indexing (8 zips at a time, about 55,000 zips in the six JP2 sets).

## Not done yet

- The NVMe is empty after every stop/start of the search box: run `to-nvme.sh` again then (not a boot unit yet).
- Cloud Optimized GeoTIFF copies (RGB, about 1.5 TB more) for fast window reads: a later batch job.
- The `massgis` database (parcels, assessor tables, building outlines) on the data box.
