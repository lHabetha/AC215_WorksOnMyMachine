# Earthgrep research VM: guide for coding agents

You are on **`eg-research-anthony`**, Anthony Sciola's research VM in the Earthgrep AWS account (094028239533,
Oregon `us-west-2`). Anthony works on year-over-year change detection over Google's AlphaEarth Satellite Embedding
dataset (AEF). This file is kept at `~/AGENTS.md` and `~/CLAUDE.md` (refreshed from
`s3://earthgrep-data-094028239533-usw2/research/AGENTS.md` at every boot); its source is
`infra/aws/research/AGENTS.md` in the repo `lHabetha/AC215_WorksOnMyMachine`.

## The machine

| | |
|---|---|
| Size | r7i.2xlarge: 8 vCPU, 64 GB RAM. Anthony may resize it (stop, change type, start); r7i.4xlarge = 128 GB |
| Disk | one 300 GB gp3 root disk (250 MB/s, 3,000 IOPS). It **survives stops**; `/data/index` holds the index copies |
| OS | Ubuntu 24.04, user `ubuntu` (sudo). SSM terminal sessions start as `ssm-user`: `sudo su - ubuntu` |
| Tools | AWS CLI v2, `uv` (`~/.local/bin/uv`), git, tmux, jq, build-essential, python3 |
| Env | `/etc/earthgrep-research.env` (sourced by login shells): `EARTHGREP_DATA_BUCKET`, `AWS_REGION`, `IDLE_HOURS` |
| Role | `eg-research`: read the whole data bucket, write `s3://earthgrep-data-094028239533-usw2/research/` |
| Auto-stop | `eg-idle-stop.timer` stops the VM after **12 h** with 1-minute load < 0.5 and network < 1 MB/s. An open SSH/VS Code session does not count as work. A job that computes or downloads keeps it awake |
| Logs | `/var/log/earthgrep/{user-data,fetch}.log`, `journalctl -u eg-fetch -u eg-idle-stop` |

Run long jobs so they survive a closed laptop: `tmux`, or `systemd-run --user --unit=myjob …`. Running costs about
$0.53/hour; a stopped VM costs only its disk (~$30/month).

## Where the data is

Bucket **`s3://earthgrep-data-094028239533-usw2/`** (read-only except `research/`):

```
index/l40-<year>/<build_id>/      40 m layer, k = 65,536 clusters, years 2017–2025, ~1.97 TB per year in total
index/l320-<year>/<build_id>/     320 m layer, k = 4,096 clusters, ~31 GB per year
  <REGION>.bin                    one file per region (590 regions in 43 countries, Americas + Europe)
  <REGION>.offsets
  centroids.f32                   float32 [k, 64], unit rows (one global set per build)
  manifest.json                   build parameters, per-region counts and sizes, sha256 of every file
imagery/                          NAIP footprint index (used by the app)
research/                         yours: results, intermediate layers (write here, e.g. research/anthony/...)
```

- A **build** counts only once its `manifest.json` exists. Use the newest finished build of each layer
  (`eg-fetch` does this); there is normally one per layer.
- **Region names** are the manifest's `regions` keys: US states are `US-XX` (e.g. `US-MA`, `US-RI`), other countries
  use their ISO code or ISO 3166-2 subdivision (e.g. `NL`, `UY-MO`). List them with `eg-fetch --list [year]`.
- 40 m layers before 2025 are in S3 Infrequent Access: reading costs $0.01/GB extra (all 9 years of Germany ≈ $1.5).
  Copy once to the disk and keep it there, rather than re-reading from S3 every run.

### File format (`manifest.json` → `format` says the same)

`<REGION>.bin`: for each cluster c = 0 … k−1 in order, one block of `int8 vectors [n_c, 64]` followed by
`uint64 cell ids [n_c]`, little-endian. `<REGION>.offsets`: `uint64 [k, 2]` = (byte offset of cluster c's block,
n_c). So a region costs 72 bytes per cell, and **every cell of the region is in its file**: the shards are the full
40 m (or 320 m) layer, only ordered by cluster instead of by place.

- **De-quantise:** `((v / 127.5) ** 2) * sign(v)` → unit vectors (dot product = cosine similarity). Masked cells
  (`-128`) were dropped at build time.
- **Cell id** (repo `docs/decisions.md` D6, `earthgrep.grid.unpack`): bits `hemisphere 1 | zone 6 | level 4 | row 24 |
  col 24`. The grid is the UTM zone's grid anchored at easting 160 m: `Cell.centre_xy()` gives the centre in EPSG
  326zz/327zz. The same place has the **same id in every year**, so years join on the id.
- Reader in the repo: `earthgrep_index.clusters.shard.Shard(bin, offsets).cluster(c)` → (vectors, ids).

To get a region of one year as one place-ordered array (no clusters), read the whole file and sort by id:

```python
import numpy as np

def load_region(bin_path, offsets_path):
    """(ids uint64 [n], vectors int8 [n, 64]) of a region, sorted by cell id."""
    off = np.fromfile(offsets_path, dtype="<u8").reshape(-1, 2)
    raw = np.fromfile(bin_path, dtype=np.uint8)
    vecs, ids = [], []
    for start, n in off[off[:, 1] > 0]:
        start, n = int(start), int(n)
        vecs.append(raw[start : start + 64 * n].view(np.int8).reshape(n, 64))
        ids.append(raw[start + 64 * n : start + 72 * n].view("<u8"))
    ids, vecs = np.concatenate(ids), np.concatenate(vecs)
    order = np.argsort(ids)
    return ids[order], vecs[order]

def dequantise(v):
    f = v.astype(np.float32) / 127.5
    return f * np.abs(f)  # = (v/127.5)**2 * sign(v)

# change between two years, cell by cell
ids_a, va = load_region("/data/index/l40-2017/<build>/NL.bin", "/data/index/l40-2017/<build>/NL.offsets")
ids_b, vb = load_region("/data/index/l40-2025/<build>/NL.bin", "/data/index/l40-2025/<build>/NL.offsets")
common, ia, ib = np.intersect1d(ids_a, ids_b, assume_unique=True, return_indices=True)
similarity = np.einsum("ij,ij->i", dequantise(va[ia]), dequantise(vb[ib]))  # 1 = unchanged, lower = changed
```

RAM: int8 vectors are 64 B per cell, float32 256 B. The Netherlands (~26 M cells) is 1.7 GB per year as int8, so all
9 years fit in 64 GB; de-quantise in chunks (or one pair of years at a time) rather than all years as float32.

## Getting data onto the disk: `eg-fetch` (the intended way)

`eg-fetch.service` runs at **every boot** and copies the regions listed in `~/earthgrep-regions.txt` (one per line;
default `NL` and `US-MA`) for every year at 40 m into `/data/index/l40-<year>/<build_id>/`. It uses `aws s3 sync`,
so after the first boot it only checks and takes seconds. By hand:

```bash
eg-fetch                                  # the regions in ~/earthgrep-regions.txt
eg-fetch DE-BY US-RI                      # these regions, all years, 40 m
EG_YEARS="2017 2025" EG_LEVELS="40 320" eg-fetch NL
eg-fetch --list 2025                      # region names and cell counts
cat /data/index/FETCHED; tail /var/log/earthgrep/fetch.log
```

To change what is fetched at boot, edit `~/earthgrep-regions.txt`. Delete what you no longer need from `/data/index`
(the disk is 300 GB; it can be grown on request).

### How long boot-up takes (rough estimates, not yet measured)

| Step | Time |
|---|---|
| `start-instances` → SSM online, you can connect | ~1–2 min |
| very first boot only: packages, AWS CLI, uv (`user-data.log` ends with `user-data done`) | ~3–5 min more |
| first `eg-fetch` of NL + US-MA, 9 years (~27 GB) | ~2–4 min (disk-bound at 250 MB/s) |
| first `eg-fetch` of all of Germany, 9 years (~145 GB) | ~10–15 min |
| `eg-fetch` at later boots (data already there) | seconds |

S3 is in the same region and goes through the VPC's free S3 endpoint; reads reach ~1 GB/s, so the disk is the
bottleneck. Check that the first fetch is done (`/data/index/FETCHED`) before starting an analysis.

## Other data sources

- **Raw AEF COGs** (10 m, all years, worldwide): `s3://us-west-2.opendata.source.coop/tge-labs/aef/v1/annual/`
  (same region, anonymous: `aws s3 ls --no-sign-request …`), also `https://data.source.coop/tge-labs/aef/v1/annual/`.
  COG overview k is a valid `10·2^k` m layer (overview 2 = 40 m). The repo's `earthgrep.aef` reads them
  (`read_level`); set `EARTHGREP_SOURCECOOP_BASE=https://s3.us-west-2.amazonaws.com/us-west-2.opendata.source.coop/`
  to read in-region. Use this for 10 m/20 m work or for places outside the 590 regions.
- **The repo:** `git clone git@github.com:lHabetha/AC215_WorksOnMyMachine.git` with Anthony's own GitHub key. `src/` is
  a uv workspace on Python 3.14 (`make sync`); read `CLAUDE.md` and `docs/CONTEXT.md` there first. Never invent data
  specs (band order, quantisation, naming); cite the dataset README.

## Rules: what not to touch

This account also runs the live app. Anthony's login can do a lot (PowerUserAccess), but the core infrastructure is
not his to change, and guardrails in his permission set block most of it anyway:

- **Do not touch the network**: VPC `10.40.0.0/16`, subnet, route tables, internet gateway, S3 endpoint, security
  groups (`eg-app`, `eg-search`, `eg-data`, `eg-research`). Changes are denied.
- **Do not touch the core VMs**: `eg-app-1`, `eg-app-2`, `eg-search`, `eg-data` (and their disks and snapshots). No
  stop/start/reboot/modify/terminate, no SSM shell or commands on them. Denied.
- **Buckets:** `index/` and `imagery/` in the data bucket are read-only; `earthgrep-ops-…`, `earthgrep-pulumi-…` and
  `earthgrep-test-…` are not for research. Write results to `s3://earthgrep-data-094028239533-usw2/research/`.
- **No** Pulumi runs, Secrets Manager or KMS changes, Cloudflare, or IAM changes (IAM is read-only).
- **Other VMs:** this VM should be enough. If a job really needs another one (e.g. a big spot box for a few hours):
  same subnet (`earthgrep-public`, `us-west-2b`) and security group `eg-research`, instance profile `eg-research`,
  tags `Owner=anthony` and `Project=earthgrep`, and stop or terminate it when done. Tell Linus about anything that
  keeps running. Budget alerts go to Linus.

Attribution wherever data or derived layers are shown: "The AlphaEarth Foundations Satellite Embedding dataset is
produced by Google and Google DeepMind." (CC-BY 4.0).
