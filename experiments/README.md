# experiments

Frozen research. Nothing here is imported by the app in src/. The write-up is docs/experiments.md.

Each folder is its own uv project (or, for `cluster10m`, plain VM scripts), outside the `src/` workspace and outside CI. Large outputs live in `gs://earthgrep-dev-layers/`, never in git.

| folder | dates | question | main result | report | reused by MS2 code? |
|---|---|---|---|---|---|
| [`first-tests/`](first-tests/) | 22–24 Sep 2026 | Tests 1–5: does click-to-find-similar work, does a click transfer across regions, how stable are vectors across years, can 8 seeds find solar farms as objects? | Within a region yes; one click does not transfer 200–700 km, a few seeds mostly do | [`docs/feasibility.md`](../docs/feasibility.md) tests 1–5, [`docs/reports/`](../docs/reports/) | Ported, not imported: `aef.py` became `src/common/earthgrep/aef.py` and `links.py` |
| [`first-osm-tests/`](first-osm-tests/) | 24 Sep 2026 | Test 6: can 50 OSM airport seeds find airports over the contiguous US (1,532 tiles)? | Works, but a country-wide run took ~1 h on a laptop (download-bound) | [`docs/feasibility.md`](../docs/feasibility.md) test 6, [`docs/reports/`](../docs/reports/) | Ported, not imported: `objects.py` became `src/common/earthgrep/objects.py` |
| [`bench-40m/`](bench-40m/) | 14–15 Oct 2026 | Experiments 1–2: how fast can we search all 5.4 B 40 m US cells, and how good are the results? | A 16,384-cluster index matches exact search at 22–87 ms; precision@50 is only 0.26, so the query is the bottleneck, not the engine | [`RESULTS.md`](bench-40m/RESULTS.md), [`showdown report`](bench-40m/results/showdown-20261015T173607Z/showdown-report.md) | **Yes, at run time:** `src/index/vm/ms2-build.sh` (MS2 index build, branch `ms2/index-build`) calls [`bench-40m/vm/setup.sh`](bench-40m/vm/setup.sh) to set up the VM disks |
| [`cluster10m/`](cluster10m/) | 16–18 Oct 2026 | Experiments 3–5: a 10 m cluster index, 10 vs 20 vs 40 m, and a concept atlas of 370 concepts | Recall@50 0.996 at 0.1 % scanned; 20 m ≈ 10 m in quality; a trained probe is the best way to build a query | [`v2/REPORT.md`](cluster10m/v2/REPORT.md), [`study/FINAL_REPORT.md`](cluster10m/study/FINAL_REPORT.md), [`atlas/ATLAS_REPORT.md`](cluster10m/atlas/ATLAS_REPORT.md) | Ported, not imported: the MS2 index build's k-means (`src/index/earthgrep_index/clusters/kmeans.py`) re-implements `scripts/c10/train2.py` (branch `ms2/index-build`) |

What follows from Experiments 1–5 is proposed as decision D12 in [`docs/decisions.md`](../docs/decisions.md) (one 20 m cluster index for all queries).
