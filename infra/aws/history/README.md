# Change store jobs (multi-year search)

Plan: `docs/multiyear-change-store.md`. Code: `src/search/earthgrep_search/history/`. Pulumi: `infra/aws/history.py`.

Every job runs on a temporary build VM, `eg-history-build`. The data box starts it (`history-vm.sh`, a job under
`infra/aws/ops/run.sh`), so nothing depends on the Mac staying awake. The VM reads `index/` in the data bucket,
writes `history/<job>/<run>/` and terminates itself when it is done, when it fails, or when the watchdog fires
(`--hours`, default 3).

| file | runs on | does |
|---|---|---|
| `start-share.sh` | Mac (once) | targeted `pulumi up` for the VM's role and security group, then starts `share` |
| `history-vm.sh` | data box | code at a git ref → S3, starts the VM, waits for DONE/FAILED, prints the result |
| `when-merged.sh` | data box | waits for `go/<name>` on main, then runs `history-vm.sh` with its arguments (unattended starts) |
| `vm.sh` | build VM | user data: uv env, the job, `out/` to S3 every 2 min, DONE/FAILED, power off |

## Phase 1: storage test (`share`)

```bash
aws login --profile earthgrep-mgmt          # alone: it swallows the rest of a paste
cd "$HOME/Documents/Master/Class/AC 215 Advanced Practical Data Science/Project/WorksOnMyMachine" && git checkout main && git pull && bash infra/aws/history/start-share.sh
infra/aws/ops/run.sh status history-vm      # progress; at the end the threshold table
```

The Pulumi preview must show 6 to create and 1 to update (`eg-search`, which gets read access to `history/`), with
nothing deleted. Later runs need only
`infra/aws/ops/run.sh infra/aws/history/history-vm.sh share [-- --frac 0.03 --seed 1]`.

The test reads whole regions for all 9 years, covering about 6 % of each country's cells (about 1 TB, mostly
S3 Infrequent Access), on an r6in.16xlarge (64 vCPU, 512 GB). It takes about 30 minutes. Rough cost: about $10 in
IA retrieval plus about $3 for the VM. Results go to `s3://earthgrep-data-094028239533-usw2/history/share/<run>/out/`:
`summary.md` (thresholds and per-region shares), `summary.json`, `regions/*.json` (histograms) and `run.log`.

## Phase 2: the store build (`build`)

```bash
infra/aws/ops/run.sh infra/aws/history/history-vm.sh build --hours 10 -- --tau 0.90
infra/aws/ops/run.sh status history-vm
```

Unattended start: `infra/aws/ops/run.sh infra/aws/history/when-merged.sh <name>` waits on the data box until
`infra/aws/history/go/<name>` (one line of `history-vm.sh` arguments) is merged into main, then starts that job.

The build runs on an i4i.32xlarge (128 vCPU, 1 TB RAM, 30 TB NVMe striped at `/mnt/nvme`), falling back to
i7ie.24xlarge and then i4i.16xlarge. The VM reads every region of all 9 years once (18 TB; roughly $160 of S3 IA
retrieval for the 8 older years) and joins them in RAM. The changed cells (`scratch/sel/`) are copied to
`s3://earthgrep-data-094028239533-usw2/history/build/sel/` every 5 minutes and copied back when a build starts, so a
stopped build resumes where it was. Then it trains PCA and the two-level k-means on a sample and writes the store
(format: `src/search/earthgrep_search/history/build.py`), uploads it to
`s3://earthgrep-data-094028239533-usw2/history/build/<run>/store/` and deletes the `sel/` copy. `-- --select-only`
stops after the first step (a trial) and keeps the copy.

The first build (4 Nov 2026) was stopped after 10 h at 21 % of the select step: it scattered every year into a
memory-mapped file on NVMe and ran each region on one core. The rewrite (5 Nov) joins in RAM and splits each region
over threads. Measured on a 4-core container, 5 M cells through select take 24 s (the old code needed more than 12
minutes); see `docs/multiyear-change-store.md` for the estimate of the world run.
