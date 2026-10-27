# multiyear-ne: years joined by cell id over New England, change evaluated on dated solar farms

Steps 1–2 of the plan in [`docs/multiyear-new-england.md`](../../docs/multiyear-new-england.md) (D20). Runs on Anthony's
research VM `eg-research-anthony` ([`infra/aws/research/`](../../infra/aws/research/README.md)): the 40 m index of the
six New England states plus NY/NJ/PA (seeds) for all nine years on its disk, read as place-ordered arrays and joined
across years by cell id.

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0).
USPVDB: USGS / LBNL (public domain). OSM data © OpenStreetMap contributors (ODbL).

## Modules

| Module | What |
|---|---|
| `layers` | shard reader (`Shard.ids/vectors/sorted/gather`), regions, years, `$EG_INDEX` (default `/data/index`), `$EG_WORK` (default `/data/work/multiyear-ne`) |
| `check` | step 1: per region, the same sorted cell ids in all nine years and as many as the manifest says; exit 1 otherwise |
| `truth` | USPVDB / OSM footprints → 40 m cell ids (centres inside; `cells_buf` buffered by one cell); `$EG_LABELS` (default `/data/labels`) |
| `score` | fixed held-out seeds (USPVDB NY/NJ/PA, before 2017, ≥ 1 ha) → q → `q · v` for every New England cell in every year |
| `first` | first look at known footprints: per-year detection, AUC of `s_B − s_A` new vs stable, estimated build year |

## Run (on the VM, as `ubuntu`)

```bash
# once: data (eg-fetch reads ~/earthgrep-regions.txt), labels, repo (git bundle from the Mac, see below)
cat /data/index/FETCHED
aws s3 sync --only-show-errors s3://$EARTHGREP_DATA_BUCKET/research/anthony/labels/ /data/labels/
cd ~/WorksOnMyMachine/experiments/multiyear-ne && uv sync && uv run pytest -q

uv run python -m multiyear_ne.check                    # must print ok for all nine regions
uv run python -m multiyear_ne.score --draw 0           # prints the run directory
uv run python -m multiyear_ne.first /data/work/multiyear-ne/<run_id>
aws s3 sync /data/work/multiyear-ne/ s3://$EARTHGREP_DATA_BUCKET/research/anthony/multiyear-ne/
```

Long runs go in `tmux` so they survive a closed session.

**Repo on the VM without a GitHub key** (from the Mac, repo root):

```bash
git bundle create /tmp/wom.bundle exp/multiyear-ne
aws s3 cp /tmp/wom.bundle s3://earthgrep-data-094028239533-usw2/research/anthony/repo/wom.bundle --profile earthgrep
# on the VM: first time `git clone -b exp/multiyear-ne <bundle> ~/WorksOnMyMachine`, later `git pull <bundle> exp/multiyear-ne`
```

## Results

Numbers go here and in the plan, each with its `run_id`.
