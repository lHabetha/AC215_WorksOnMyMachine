# multiyear-ne: years joined by cell id over New England, change evaluated on dated solar farms

Steps 1–2 of the plan in [`docs/multiyear-new-england.md`](../../docs/multiyear-new-england.md) (D22). Runs on Anthony's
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
| `drift`, `plot_drift` | per-cell cosine between years (consecutive and vs 2025), histogram, chart and table |
| `sample_pairs`, `gallery` | random cells per cosine band (2021 vs 2023) and a NAIP before/after page of them |
| `forest`, `nlcd` | change truth per 40 m cell: Hansen GFC v1.13 forest loss (T4) and OSM forest seeds; Annual NLCD 1.2 land cover per year (T5 became developed, T6 farmland lost to development) |
| `keyframe`, `plot_keyframe` | 2025 in full plus, per older year, only cells with cos to 2025 below τ, vs exact per-year search: storage, recall@K, exact-score gap, solar change check |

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

Long runs go in a transient unit so they survive a closed session, e.g. `systemd-run --unit=eg-keyframe -p User=ubuntu -p WorkingDirectory=$PWD bash -lc 'uv run python -m multiyear_ne.keyframe <run> > /data/work/multiyear-ne/keyframe.log 2>&1'`. (Over SSM, which runs as root, `tmux has-session` does not see `ubuntu`'s sessions.)

**Repo on the VM without a GitHub key** (from the Mac, repo root):

```bash
git bundle create /tmp/wom.bundle exp/multiyear-ne
aws s3 cp /tmp/wom.bundle s3://earthgrep-data-094028239533-usw2/research/anthony/repo/wom.bundle --profile earthgrep
# on the VM: first time `git clone -b exp/multiyear-ne <bundle> ~/WorksOnMyMachine`, later `git pull <bundle> exp/multiyear-ne`
```

## Results

Numbers go here and in the plan, each with its `run_id`. All over New England at 40 m, 107.3 M cells per year.

- **Years join by cell id** (`check`, run `20261027T200748Z-255658a0`): all nine regions have the same sorted ids in all
  nine years.
- **Change at known solar farms** (`first`, score run `20261027T201014Z-33f1cd1e`,
  [`results/first-p10-…json`](results/first-p10-20261027T201014Z-33f1cd1e.json)): AUC of `s_B − s_A`, new vs
  pre-existing sites, 0.94 (T2a 2017→2025), 0.95 (T2b 2018→2023), 1.00 (T2c Maine 2020→2025), against 0.40–0.45 for
  `s_B` alone.
- **Drift** (run `20261027T201205Z-9a51cab8`, [`results/drift-…md`](results/drift-20261027T201205Z-9a51cab8.md)): no
  cell is byte-identical between years; median consecutive cosine ≈ 0.984. Consecutive years: 95–97 % of cells at
  ≥ 0.95, 55–76 % at ≥ 0.98 (Netherlands for comparison: 65–83 % at ≥ 0.95). Against 2025: 75 % (2017) to 95 % (2024)
  at ≥ 0.95. 2023 is unusual (only 34 % at ≥ 0.98 vs 2025).
- **What the bands look like** (run `20261027T204338Z-34a57689`, NAIP 2021 vs 2023; the page is in
  `s3://…/research/anthony/multiyear-ne/gallery-2021-2023-20261027T204338Z-34a57689.html`, too big for git): at 0.98
  and 0.95 nothing changes visibly (0.95 is mostly cropland in another stage); logging shows around 0.90; clear-cuts
  and new clearings below 0.80.
- **Keyframe** (runs `20261028T012924Z-5a4ac515` and `20261029T025008Z-e5a81eb8`, all nine thresholds in
  [`results/keyframe-…-all.md`](results/keyframe-20261029T025008Z-e5a81eb8-all.md), chart
  [`.png`](results/keyframe-20261029T025008Z-e5a81eb8-all.png)): keep 2025 in full, and for each older year only
  cells whose cos to 2025 is below τ.

  | τ | stored, 9 years | solar recall@1,000 mean (worst year) | land-cover recall@1,000 median | land-cover quality loss median |
  |---|---|---|---|---|
  | 0.90 | 15 % | 29 % (17 %) | 17 % | 101 % |
  | 0.95 | 24 % | 67 % (40 %) | 21 % | 77 % |
  | 0.96 | 31 % | 80 % (58 %) | 23 % | 67 % |
  | 0.97 | 43 % | 92 % (79 %) | 29 % | 58 % |
  | 0.98 | 67 % | 99 % (96 %) | 46 % | 38 % |

  Quality loss = drop in mean exact score of the keyframe's top 1,000 as a share of the exact top 1,000's score range
  (0.014 in cosine, median). Only 0.98 matches exact search, and it saves a third. Below 0.95 storage hardly falls
  (few cells sit between 0.90 and 0.95) while search quality does. The solar change check is not hurt at any τ: AUC
  0.96–0.97 vs 0.94 exact, and pre-existing farms flagged as new drop from 18 % to 3–10 % (T2a), because unchanged
  cells no longer add year-to-year noise.
