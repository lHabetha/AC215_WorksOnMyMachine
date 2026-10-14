# bench-40m — compressed first pass + exact re-rank over the 40 m CONUS layer

Benchmark of how well PCA-k × b-bit codes (and sign bits) plus an exact int8 re-rank reproduce exact top-K search
over every valid 40 m cell of the contiguous US, 2024 (1,532 AEF tiles). Plan: [PLAN.md](PLAN.md); spec as given:
[SPEC.md](SPEC.md); numbers go to RESULTS.md (every number cites its `run_id` and result file).

This is a runbook: everything below rebuilds the benchmark from nothing. All gcloud commands use the separate
`earthgrep` configuration (`export CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep`); never the `default` one.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).

## 1. VM from zero

The VM `earthgrep-bench` (created in the Console) is: machine type `n2-custom-12-131072-ext` (12 vCPU, 128 GiB),
zone us-central1-c, provisioning model SPOT with termination action STOP, Debian 12 on a 50 GB boot disk, two
375 GB local NVMe SSDs, and the Storage **read-write** access scope (needed to write the backup bucket; scopes can
only be changed while the VM is stopped). Local SSDs are wiped by a stop, a spot preemption or a delete, not by an
in-guest reboot (tested: after `sudo systemctl reboot` the array came back as /dev/md127 with its data and
`vm/setup.sh` re-mounted it).

```bash
# from the repo root on the Mac
experiments/bench-40m/scripts/sync_to_vm.sh            # code -> ~/repo on the VM, commit -> ~/repo/GIT_COMMIT
gcloud compute ssh earthgrep-bench --zone=us-central1-c
bash ~/repo/experiments/bench-40m/vm/setup.sh          # RAID0 of both SSDs at /mnt/data, packages, uv (idempotent)
source ~/.local/bin/env                                # uv on PATH in this shell
cd ~/repo && uv sync --all-packages --frozen           # workspace (ingest)
cd experiments/bench-40m && uv sync --frozen && uv run pytest -q
```

Run everything long-lived inside `tmux` (`tmux new -s NAME`, detach `Ctrl-b d`, `tmux attach -t NAME`).

Disk speed of the RAID, measured with fio: [results/phaseA-fio.json](results/phaseA-fio.json).

**On a Mac whose `~/Documents` syncs to iCloud:** iCloud marks files inside a `.venv` folder hidden a few minutes
after they are written, and Python ≥ 3.13 skips hidden `.pth` files, so editable installs stop importing
(`ModuleNotFoundError: earthgrep`). Keep the venv outside iCloud and link it:
`mkdir -p ~/.local/venvs/bench40m && ln -s ~/.local/venvs/bench40m .venv && uv sync`.

## 2. Bucket (backup of layers and runs)

`gs://earthgrep-dev-layers`: us-central1, Standard, uniform bucket-level access, public access prevention, Google's
default 7-day soft delete (deleted or overwritten objects stay billable for 7 days).

```bash
gcloud storage buckets create gs://earthgrep-dev-layers --location=us-central1 --default-storage-class=STANDARD \
  --uniform-bucket-level-access --public-access-prevention
```

Price: Standard storage, US regional, $0.020 per GiB-month (Cloud Billing catalog SKU "Standard Storage US
Regional", 14 Oct 2026). Egress to a VM in us-central1 is free.

On the VM (both scripts refuse to run elsewhere; gcloud runs as the VM's service account):

```bash
S=~/repo/experiments/bench-40m/scripts
$S/backup.sh  [--data-dir /mnt/data] [--bucket gs://earthgrep-dev-layers] [--year 2024] [--levels "40 320"]
$S/restore.sh [--data-dir /mnt/data] [--bucket gs://earthgrep-dev-layers] [--year 2024] [--levels "40 320"] [--utm-zone 14N]
```

Both copy `.npy` files first and `.json` sidecars in a second pass, and skip `*.tmp`, so an interrupted copy never
leaves a sidecar (which marks a tile complete) without its data. `backup.sh` also copies `runs/`; `restore.sh`
restores it unless `--utm-zone` is given.

Measured 14 Oct 2026 ([results/phaseB-backup-restore.json](results/phaseB-backup-restore.json)): the backup of
l40 (411 GB) and l320 (6.4 GB) took 311 s; restoring one UTM zone (11N, 165 tiles, 44.3 GB) took 34 s
(1.3 GB/s), so a full l40 restore takes about 316 s **[calc]**. The bucket then holds 417.7 GB = 389 GiB ≈ $7.78/month.

## 3. After a stop or a spot preemption

The VM keeps its boot disk but the local SSDs come back blank. Starting the VM again is a decision for the owner
(it costs money); then, from the repo root on the Mac:

```bash
experiments/bench-40m/scripts/sync_to_vm.sh
gcloud compute ssh earthgrep-bench --zone=us-central1-c
bash ~/repo/experiments/bench-40m/vm/setup.sh && source ~/.local/bin/env
~/repo/experiments/bench-40m/scripts/restore.sh        # layers + runs from the bucket
cd ~/repo && uv sync --all-packages --frozen && cd experiments/bench-40m && uv sync --frozen
```

## 4. Ingest (Phase B)

```bash
cd ~/repo && EARTHGREP_DATA_DIR=/mnt/data uv run python -m earthgrep_ingest --year 2024 --levels 40 320 \
  --region conus-land --source gcs --workers 48            # resumable; ~11 min for all 1,532 tiles
cd experiments/bench-40m && uv run python -m bench40m.verify --data-dir /mnt/data --level 40 --spot 20
```

Measured: [results/phaseB-ingest-20261014T195912Z-9a4ae759.json](results/phaseB-ingest-20261014T195912Z-9a4ae759.json),
[results/phaseB-executor.json](results/phaseB-executor.json), verification in `results/phaseB-verify-*.json`
(decisions D11, D12 in `docs/decisions.md`).
