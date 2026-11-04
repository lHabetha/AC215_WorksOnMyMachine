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
| `kfserve` | keyframe as real index builds (`build --tau`: delta shards `$EG_KF/tau97/l40-<year>/`, same format and centroids as the year) and served by `earthgrep_search` plan + scan (`bench`: full vs keyframe, storage, warm latency, cell and site recall) |
| `gonogo` | plan §6.5 go / no-go: sites grown from cells over all of New England; (b) year-B search, (c) change, (d) (b)'s top 1,000 re-ranked by change; USPVDB labels with the D11 year rule; `--samples` writes NAIP samples of T2b |
| `history` | whole history or nothing (Linus, 31 Oct): a cell keeps all 9 years if it changed (largest change vs 2025, or spread = 1 − |mean of the 9 vectors|), else only 2025; against the per-year keyframe at the same worst case and at the same storage |
| `tryit` | team web app on the research VM (`tryit.html` its page): any preset concept or OSM tag, gained / lost / one year, an optional "was" condition, labels and NAIP before/after; see "Try it" below |
| `historystore` | the whole-history store itself (plan §4.1): `build` (history cells' vectors per year, year-major), `add-key` (their 2025 vectors); `HistoryStore.change` and `.year` search it; the try-it app's "whole history" storage option |
| `matched` | the per-year keyframe cut out of the whole-history store at the same threshold (`build --t`), `KeyframeStore` (searched by the store's rules) and `FullExact` (every cell of the full layers, the exact answer): the matched comparison |
| `roads` | new roads since 2017: OSM road segments (as mapped today) whose 40 m cells changed 2017→2025 (cos < 0.90) and were undeveloped in NLCD 2017; counts per road class, NLCD agreement, TIGER and dated-road controls, NAIP samples |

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

## Try it (team, on the research VM)

Two services on `eg-research-anthony`, both on the VM's localhost only and started at boot: the search service
(`eg-tryit-search`, port 9200, `/v1/change` on) and the try-it app (`eg-tryit-web`, port 8080; `multiyear_ne.tryit`).
Installed by `systemd` units that read `/etc/earthgrep-tryit.env`; the app reads the OSM password from Secrets Manager
at start, never from disk.

```bash
aws ec2 start-instances --profile earthgrep --region us-west-2 --instance-ids i-08442e83318bf1cc1   # if it stopped
aws ssm start-session --profile earthgrep --region us-west-2 --target i-08442e83318bf1cc1 \
  --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["8080"],"localPortNumber":["8080"]}'
# then open http://localhost:8080
```

Needs the AWS CLI with the session-manager plugin and a login allowed to open SSM sessions on the instance. After a
start the app warms up for a few minutes (`/api/health` says `"done": true`); the first search of a year pair then
takes 10–20 s while the layers load into memory, repeats ~4 s. The VM stops itself after 12 h idle ($0.53/h while
on).

What a query does: examples (a measured concept's NY/NJ/PA seeds, or up to 60 OSM polygons with a tag inside the
chosen states, left out of the results) → keep those that look the same in both years (cos ≥ 0.90) → q and the 10th
percentile lines → one `/v1/change` or `/v1/search` call → each site labelled with USPVDB, Hansen and NLCD. Checked
on the VM (1 Nov): the six presets answer; solar 2018→2023 and forest lost since 2020 as in the demo; one-year solar
in Massachusetts 2019 with OSM `plant:source=solar` examples has 14 USPVDB farms in its top 50 (12 operating by 2019).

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
- **Change queries per cell** (run `20261029T034033Z-1a52582e`, [`results/change-…md`](results/change-20261029T034033Z-1a52582e.md);
  30 held-out seeds per concept from NY/NJ/PA, q from 2025). Best method per task, precision among the top 1,000 /
  10,000 cells and recall at |P| (base rate in brackets):

  | Task | Best method | P@1k | P@10k | R@P | AUC vs stable |
  |---|---|---|---|---|---|
  | T4 deforested since 2020 (1.53 M cells, 1.4 %) | generic `1 − cos` | 91 % | 82 % | 40 % | 0.98 |
  | T5 developed since 2017 (138 k cells, 0.13 %) | developed delta | 85 % | 70 % | 25 % | 0.79 |
  | T6 farmland to development since 2022 (9.7 k cells, 0.01 %) | developed delta + farmland drop | 10 % | 2 % | 2 % | 0.50 |

  - **Forest loss needs no concept:** in New England most large vector changes *are* forest loss, so generic change
    wins (the forest gate adds 2 points at the top 1,000). This is the opposite of solar, where generic change failed.
  - **Development needs the concept:** generic change finds 7 % at the top 10,000 (it finds logging); the developed
    delta finds 70 %.
  - **T6 does not work yet:** 10 % at the top 1,000 is a 1,000× lift over the base rate but not a usable answer. Likely
    causes, to check [open]: the positives are few and scattered over a short window (2023–2024); some may be solar
    farms on farmland, which NLCD can count as developed but the residential/commercial seeds do not resemble.
- **Why T6 fails** (`t6`, runs `20261029T035518Z-34477d89` and `20261029T040153Z-7bdc3ebe`; NAIP page of the first
  run's samples: [Farmland to Development](https://claude.ai/artifact/9k88GS4cnXeCg9LkUJAbXw), private):
  - **Not solar:** 224 of 9,716 positives (2.3 %) lie on a known solar farm; leaving them out changes nothing.
  - **The truth is thin and noisy:** 60 % of positives have no positive neighbour, and 83 % only reach NLCD class 22.
    On NAIP, about 5 of 20 random positives show visible construction. NAIP ends in 2023, though, and 55 % of positives
    were first developed in 2024.
  - **The search finds development, mostly not from farmland:** among the top 1,000 cells of the change methods, 37–39 %
    became developed after 2022 by NLCD from any cover. Of 20 sampled misses, about 15 are visibly new warehouses,
    parking lots, housing or clearings on NAIP (NLCD lags or calls them barren/open space), mostly on former forest.
  - **The farmland condition is the weak link:** precision at the top 1,000 by truth (strict / clustered / farmland incl.
    grassland 71 / developed from anything):

    | method | strict | cluster | open | any |
    |---|---|---|---|---|
    | dev delta + farm drop, year-matched q | 10 % | 10 % | 13 % | 39 % |
    | same, soft farmland gate (p1 of seed cells) | 10 % | 10 % | 13 % | 37 % |
    | same, relative gate (more farmland than forest or developed in 2022) | 11 % | 11 % | 14 % | 17 % |

    No farmland condition tried (absolute, soft, relative) separates farmland-to-development from forest-to-development
    well. Year-matched query vectors and the solar query did not help either.
  - **Hard gates hurt:** requiring the seed line (p10 of the seeds' means) per cell removes most true positives
    (AUC drops to 0.3–0.5) without improving the top lists. Rank by the delta; gate softly if at all.
  - **Keyframe:** at 0.95 and 0.97 the top-10,000 precision and R@P are identical to the full layers for all three
    tasks. The cells that matter changed enough to be stored. Year A is stored for 14–36 % (T4), 25–53 % (T5) and
    9–26 % (T6) of cells. Only AUC moves (±0.03), from unstored cells tying at zero change.
- **Keyframe served by `src/search`** (`kfserve`, τ = 0.97, run `20261029T054231Z-2445e838`,
  [`results/kfserve-…md`](results/kfserve-20261029T054231Z-2445e838.md)): the delta shards are ordinary index builds,
  so the service's `plan` and `Scanner` search them unchanged. A year's search = scan that year's delta, scan 2025, drop
  2025 hits whose cell is stored for the year, merge. Same 21 queries as `keyframe` (solar + 20 land-cover centroids),
  service defaults (scan fraction 0.004, at least 655,360 cells, top 20,000), years 2017–2024. The reference is the
  full layer searched the same way, not exact search.

  | | full | keyframe |
  |---|---|---|
  | storage, 9 years | 69.6 GB (7.7 GB a year) | 29.9 GB (43 %): 2025 plus deltas of 1.1 GB (2024) to 4.1 GB (2017) |
  | warm scan, one year | 95–111 ms (median per year) | 210–229 ms: two scans, each held up by the 655,360-cell floor |
  | solar, cell recall@1k / site recall@50 | | 0.73–0.99 / 0.82–1.00; worst 2022, 2024, 2019 as before |
  | land cover, cell recall@1k / site recall@50 (medians) | | 0.23–0.42 / 0.28–0.42 |

  This repeats the offline result with the real search code: a query for something that changed (solar) finds almost
  the same cells and sites; a broad land-cover query does not, because unchanged cells are scored with their 2025
  vector and small differences reorder near-tied top lists. Keyframe search costs about 2× the scan time, since the
  delta scan is not cheaper than a full year (the cell floor dominates); for change queries over several years the 2025
  scan is shared. The drop check uses a binary search over the year's sorted stored ids; `np.isin` re-sorted all
  ~57 M ids on every query and made the first run ~25× slower.
- **New roads since 2017** (`roads`, run `20261029T172535Z-229688a3`,
  [`results/roads-…json`](results/roads-20261029T172535Z-229688a3.json); NAIP 2016 vs 2023 page of the samples:
  [New Roads Since 2017](https://claude.ai/artifact/7hhe9gKUtJdf4GD5G4DyjD), private). A street is too narrow to see at
  40 m, so the unit is the OSM road segment: 1.86 M segments (422,000 km) of motorway to track. A segment of at least 3
  cells is a **candidate** when at least half its cells changed (cos(v_2017, v_2025) < 0.90) and were undeveloped in
  NLCD 2017. 16,456 segments (5,900 km, 1.4 % of road km) are candidates.

  | class | candidates (km) | also new by NLCD (½ the cells undeveloped 2017, developed 2025) | NLCD-new found | NAIP sample |
  |---|---|---|---|---|
  | residential | 2,937 (999) | 53 % | 90 % | ~8 of 10 new streets or construction |
  | service | 9,338 (2,005) | 38 % | 70 % | ~7 of 8 new driveways, lots, buildings |
  | track | 3,938 (2,746) | 2 % | 43 % | logging beside existing tracks; ~1 of 6 a new road |
  | unclassified | 125 (121) | 19 % | 75 % | |
  | tertiary to motorway | 32 (16) | 28 % | 63 % | 2–3 of 8: one new trunk road, one bridge; the rest vegetation next to old roads, water |
  | all | 16,456 (5,913) | 32 % | 75 % | |

  - **Works for new streets with development:** residential and service candidates are mostly subdivisions, lots and
    commercial sites with their roads, and they find 70–90 % of the segments NLCD calls newly developed.
  - **Tracks are logging:** most track candidates are cuts along a track that already existed. NLCD (2 %) agrees they
    are not development. A forest-loss query, not a new-road query.
  - **Major roads: almost nothing**, as expected for New England; most hits are changes beside an old road.
  - **Controls:** TIGER-imported ways (in OSM since 2007–2008) are candidates at 0.6 % vs 1.0 % for other ways and make
    up 12 % of candidates; on NAIP about 3 of 8 show new development along an older road, the rest logging or fields.
    6 of 6 random non-candidate residential ways are unchanged. NLCD does map roads as developed (74 % of TIGER-road
    cells were developed in 2017; motorway 99 %, residential 80 %, track 15 %), so the "undeveloped in 2017" rule
    excludes most old paved roads.
  - **OSM dates are no truth:** 29 ways carry a `start_date` / `opening_date` in 2017–2024 (more are planned dates);
    the 3 new residential streets among them are candidates, the rest are rebuilt roads with no land change
    (cos 0.93–0.99).
- **Go / no-go of plan §6.5** (`gonogo`, run `20261029T184720Z-a99b69f1` over seed draws 0–2,
  [`results/gonogo-…md`](results/gonogo-20261029T184720Z-a99b69f1.md); NAIP page of draw 0's top T2b sites:
  [Solar Built 2018-2023](https://claude.ai/artifact/5yxb94Htrk1Ty7FCWQsjZR), private). Sites over all of New
  England, ranked; labels from USPVDB footprints buffered by one cell.
  - **(b) year-B search finds almost no USPVDB sites:** 0–3 new facilities in its top 100 and 96–100 % of its top 50
    on no registry site, for every window, draw and line. On NAIP its top 20 are existing schools, flat roofs and
    sports fields that score ≈ 0.9 in both years.
  - **(c) change finds new solar:** T2b 24 (18–28) new facilities in the top 100, T2a 8–9, T2c Maine 18 (p5) or
    13 (p10). Stable share 0 %. On NAIP all 40 of draw 0's top T2b sites are real new construction, 9 of them solar
    farms (one not in USPVDB); the rest are warehouses, parking, apartments, subdivisions and gravel pits.
  - **(d)** (b)'s top 1,000 re-ranked by change: 2–7 new facilities; year-B search alone does not reach the solar farms.
  - The margin (0 to 0.1) changes nothing; p25 is no better than p5/p10.
  - So the formal test passes trivially ((b) has nothing to halve or keep). Change queries work; the solar concept
    vector does not separate arrays from other new built surfaces.
- **Farmland converted to solar** (`scripts/farm_solar_change.py`, needs `/v1/change` from branch
  `feat/change-search`; [`results/farm-solar-2018-2023.json`](results/farm-solar-2018-2023.json),
  [`results/farm-solar-2020-2025.json`](results/farm-solar-2020-2025.json); NAIP page of the top 40:
  [Farmland to Solar](https://claude.ai/artifact/M35Y3GE6YYfb759N4oBovQ), private). Gained solar (draw 0 query, p10
  lines) plus the condition "farmland score in year A ≥ a percentile of 30 NLCD-checked farmland seeds' cells":

  | top 100, 2018→2023 | new USPVDB farms on farmland in 2018 (NLCD) | new on forest | on no USPVDB site |
  |---|---|---|---|
  | no condition | 4 | 13 | 80 |
  | was farmland, p1 | 8 | 12 | 76 |
  | was farmland, p10 | **13** | 6 | 71 |
  | was farmland, p25 | 12 | 5 | 79 |

  On NAIP, 22 of the p10 top 40 are solar farms (at least 4 not in USPVDB), against 9 of 40 without the condition;
  the rest are new houses, warehouses, parking and gravel pits on former fields. 2020→2025 is weak before any
  condition (5 new farms in the top 100; 2–3 on farmland with it): every window ending in 2025 has been weak [open].
- **Whole history or nothing vs per-year keyframe** (`history`, run `20261101T010938Z-4cbe0367`,
  [`results/history-…md`](results/history-20261101T010938Z-4cbe0367.md)). Same queries and checks as the keyframe
  run; storage as a share of the full nine years (69.6 GB):

  | worst-case cos of a stand-in | whole history: cells with history / storage | per-year keyframe: storage |
  |---|---|---|
  | 0.98 | 93 % / 94 % | 66 % |
  | 0.97 | 69 % / 73 % | 43 % |
  | 0.95 | 34 % / 41 % | 24 % |
  | 0.90 | 9 % / 19 % | 15 % |

  At equal storage the two are a tie (solar R@1k mean (worst year), land-cover R@1k, land-cover quality loss):

  | storage | whole history, largest change | whole history, spread | per-year keyframe |
  |---|---|---|---|
  | 73 % | 100 % (99 %), 54 %, 37 % | 100 % (98 %), 60 %, 30 % | 99 % (98 %), 54 %, 28 % |
  | 41 % | 93 % (79 %), 27 %, 64 % | 93 % (76 %), 26 %, 63 % | 91 % (76 %), 29 %, 59 % |
  | 19 % | 53 % (33 %), 19 %, 92 % | 48 % (30 %), 20 %, 88 % | 53 % (27 %), 20 %, 86 % |

  - At the same worst case, whole history stores 1.3–1.7× as much (it always contains the keyframe's set), but it is
    also more accurate there, because more is exact. Per gigabyte the schemes are the same.
  - Change checks do not separate them: T2 (solar change at USPVDB sites, AUC 0.94–0.96) and T4 (forest loss,
    generic P@10k 82.3 %, R@P 39.7 %) are identical to exact search in every configuration, because the cells that
    carry a change are kept by all of them.
  - Spread and largest change perform about the same; spread is a little better for land cover
    at 73 %, largest change for the worst solar year at 41 % and 19 %.
  - So the choice is about serving, not storage: whole history gives one layer with a per-cell flag and exact,
    contiguous histories (simpler `/v1/change`, trajectories); per-year keyframe gives eight year builds and stand-ins.
- **The same comparison on the Netherlands** (`history --regions NL`, run `20261101T041548Z-a36fadfb`,
  [`results/history-…md`](results/history-20261101T041548Z-a36fadfb.md); no T2/T4 truth there). Much more changes:
  at t = 0.05, 42 % of Dutch cells have history (New England 34 %), 49 % of the nine years' storage (41 %). At equal
  storage it is not a tie everywhere (solar R@1k mean (worst year), land-cover R@1k, quality loss):

  | storage | whole history, largest change | whole history, spread | per-year keyframe |
  |---|---|---|---|
  | 83 % | 93 % (86 %), 93 %, 6 % | 97 % (95 %), 99 %, 1 % | 94 % (81 %), 95 %, 2 % |
  | 69 % | 67 % (60 %), 51 %, 33 % | 65 % (58 %), 52 %, 33 % | 76 % (47 %), 61 %, 25 % |
  | 49 % | 43 % (31 %), 31 %, 53 % | 39 % (28 %), 30 %, 55 % | 48 % (30 %), 33 %, 51 % |
  | 35 % | 29 % (19 %), 25 %, 75 % | 28 % (17 %), 26 %, 72 % | 32 % (18 %), 26 %, 72 % |

  - At 69 % the per-year keyframe is about 10 points better; at 49 % and 35 % they are even; at 83 % spread is the
    best of all. A likely cause is farming: crop rotation makes many cells differ in some years only, which the
    per-year keyframe stores year by year while whole history pays for all nine. (The "solar" query here is the
    US solar seed vector, used only as one more query.)
  - So in farm-heavy regions whole history costs some quality per gigabyte at mid storage; serving simplicity is
    still its argument, and spread is the better score at high storage.
- **Demo queries through the search service** (`scripts/demo_queries.py` on the VM, `scripts/demo_page.py` for the
  page; run `20261030T235731Z-c361ed37`, [`results/demo-…json`](results/demo-20261030T235731Z-c361ed37.json); page:
  [Earthgrep Multiyear Queries](https://claude.ai/artifact/X96witM9WqZtkZNzCT57v3), private). Five questions, each
  one call to `/v1/change` or `/v1/search` on an older layer, with the examples and p10 lines measured above; top
  100 sites against the registries, warm time on the VM:

  | Question | Call | Top 100 matching the truth | Warm |
  |---|---|---|---|
  | Solar farms built in New England 2018→2023 | change, gained | 18 new USPVDB farms | 3.8 s |
  | Farmland converted to solar 2018→2023 | change, gained + farmland condition | 28 | 3.7 s |
  | Forest lost in New England since 2020 | change, lost | 94 with Hansen loss 2021–2025 (6 M candidate cap hit) | 5.0 s |
  | Areas that became developed since 2017 | change, gained | 83 newly developed in NLCD | 3.9 s |
  | Solar farms in Massachusetts in 2019 | search on `l40-2019`, in-state examples left out | 60 operating by 2019 | 0.2 s |
- **Whole-history store, built and searched** (`historystore`; New England at t = 0.05; full vs store comparison run
  `20261101T041103Z-50a48500`, [`results/history-compare-…md`](results/history-compare-20261101T041103Z-50a48500.md);
  photo strips: [History Photo Strips](https://claude.ai/artifact/ERRrUtjk5xZdHYkg35THqq), private).
  - **Size:** 36.6 M of 107.3 M cells (34 %) have history. Their eight older years take 19.1 GB, their 2025 copy
    2.3 GB, and the 2025 layer 7.7 GB: 29.2 GB in all, 42 % of the full nine years (69.6 GB). Without the 2025 copy
    it is 26.8 GB (38 %), but then a change ending in 2025 has to join 37 M cells through the row index (17 s).
  - **Change queries** read the history cells of two years and score them exactly: about 6 s for all of New England,
    against 3.5–5 s on full layers (which scan 10 % of the clusters and join). One-year searches: 1.4–2 s against
    0.2 s.
  - **Same answers where it counts** (ten queries, top 50 sites): every "gained" query has 100 % overlap and the same
    registry counts; forest lost 72–80 % overlap, with the store finding as many or more Hansen-confirmed sites (49 vs
    46 since 2020), because it is exact while the full-layer path hits its 6 M candidate cap; OSM golf courses and
    farmland lost 92–96 %; one-year OSM solar 96 %. Broad land cover in one year differs most (forest in Connecticut
    in 2017: 14 %), as in the storage comparison: near-ties reshuffle.
  - **What the store keeps** (strips, 8 random cells per band): 73 % of history cells have a max change of 0.05–0.10,
    and those show no visible change on NAIP; clear-cuts, construction and crop rotation appear above about 0.2
    (8 % of history cells). So for change queries a higher threshold would shrink the store a lot without losing
    visible change, at the price of broad single-year search quality (`history` table above).
- **Whole history vs per-year keyframe at the same threshold** (`matched`; t = 0.05, i.e. τ = 0.95 for both;
  `scripts/matched_compare.py`, run `20261103T222044Z-4d40d479`,
  [`results/matched-compare-…md`](results/matched-compare-20261103T222044Z-4d40d479.md)). Both searched exactly on the
  cells they hold, against every cell of the full layers.
  - **Storage:** keyframe 19.0 GB (27 % of the full 69.6 GB), whole history 29.2 GB (42 %).
  - **Change ending in 2025:** both exact; keyframe faster (3.3–5.2 s vs 6.3–6.5 s).
  - **Change between two older years:** whole history exact (100 % top-50 overlap) and faster (6.3–7.5 s); the
    keyframe 80–94 % and 8–11 s (its years hold different cells, so it joins by id and fills in 2025 vectors).
  - **One year:** keyframe 0.8–0.95 s vs 1.5–2.1 s. Its stand-ins (a cell's 2025 vector for a year it does not
    store) were scored by the year's query, which scores another year's vector of the same place lower (MA solar
    2019: median 0.029, more than the 0.015 spread of the top 50), so they fell out of the list.
- **Stand-ins scored by the 2025 query** (`key_query`, on by default in the try-it app; `scripts/standin_query.py`,
  run `20261104T010205Z-3ab72c98`, [`results/standin-query-…md`](results/standin-query-20261104T010205Z-3ab72c98.md);
  NAIP check `scripts/standin_gallery.py`, run `20261104T011516Z-04de8f4b`, verdicts
  [`results/standin-gallery-verdicts.json`](results/standin-gallery-verdicts.json), page:
  [Stand-in Solar Check](https://claude.ai/artifact/RBQj4jmaP4btr3KDY15dZg), private). It moves one-year lists away
  from the exact answer (New England solar 2019: keyframe 12 % overlap) but not away from solar: by eye on NAIP 2018
  and 2021, the sites only it finds are solar as often or more (MA 2019 OSM: 11 vs 10 of 21; New England 2019:
  6 vs 1 of 44; Connecticut 2018: 0 vs 0 of 32, where the preset solar concept finds roofs and parking either
  way). Overlap with the exact answer is not the measure for one-year search; registries and photos are. Forest
  and developed one-year searches are poor on every store (12–30 % overlap): there stand-ins score higher than the
  year's own cells [open].
- **Older-year changes checked on NAIP** (`scripts/change_gallery.py`, run `20261104T013028Z-2e9101eb`, verdicts
  [`results/change-gallery-verdicts.json`](results/change-gallery-verdicts.json), page:
  [Keyframe Change Check](https://claude.ai/artifact/4HSEdFagzPrAbr4Wbv56u7), private). The keyframe's lower overlap
  on changes between two older years is not a loss of quality: of the sites only one list has, 19 of 36 show the
  asked change for exact and 19 of 36 for the keyframe (forest lost 2018→2021: 8 vs 9 of 9; developed 2019→2023:
  10 vs 10 of 10; farmland to solar: 1 vs 0 of 3; solar 2018→2023 and golf 2017→2023: none either way). Registry
  counts are equal or higher for the keyframe except NLCD-developed on forest lost (21 vs 24). 24 of its 36 differing
  sites use the 2025 vector for the later year, none for the earlier. At t = 0.05 the keyframe matches whole history
  on quality in every test; whole history stays faster on older-year changes and needs no join by id.
