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
Job 2 waits for the new, smaller search box (Linus, 26 Nov: search moves to it after the recluster; it is started
there by hand: `EG_BOX=eg-search infra/aws/ops/run.sh infra/aws/massgis/to-nvme.sh`).

1. `copy-raw.sh` on the data box: server-side copy MassGIS -> `massgis/raw/`, newest year first; writes
   `massgis/raw/DONE` (files and bytes per set) at the end.
2. `to-nvme.sh` on the search box: waits for `DONE` and for the search box switch (`eg-switch`, history-sync) to
   finish, then copies set by set onto the NVMe. Before each set it checks
   that the free space left afterwards stays above the S3 mirror's remaining growth plus a reserve (500 GB by
   default) for the index, change-store rebuilds and the recluster. Without room it waits and checks every 10 min
   for up to 3 days, so it goes on by itself when another job frees space. Idle I/O priority, 300 MB/s cap.

Progress (Mac): `infra/aws/ops/run.sh status copy-raw` (later `EG_BOX=eg-search infra/aws/ops/run.sh status to-nvme`).
Full logs: `s3://earthgrep-ops-094028239533-usw2/logs/{data,search}/jobs/`.

## Not done yet

- The NVMe is empty after every stop/start of the search box: run `to-nvme.sh` again then (not a boot unit yet).
- Cloud Optimized GeoTIFF copies (RGB, about 1.5 TB more) for fast window reads: a later batch job.
- The `massgis` database (parcels, assessor tables, building outlines) on the data box.
