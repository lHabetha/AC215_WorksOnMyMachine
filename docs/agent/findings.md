# Agent quality work, 5 to 11 Nov 2026: what was measured and what changed

One page for whoever works on `main` next. The full record (every run, table and decision) is
[`experiment-log.md`](experiment-log.md); how the benchmark scores is [`benchmark.md`](benchmark.md); decisions are
D37 and D38 in [`../decisions.md`](../decisions.md). Branch `agent/seeds` (it contains `bench/quality`).

## The benchmarks

| set | file | what it asks | how a row is judged |
|---|---|---|---|
| Quality, 20 queries | `scripts/bench_queries.py` | "golf courses in Massachusetts", "nuclear power plants in France", ...: 20 new searches, US and EU, easy and known-weak concepts | Precision of the shown places and recall against OSM objects frozen in `scripts/truth/` (the agent's own examples are held out), plus precision of the places Haiku labelled yes |
| Recall, 3 queries | same file, `all_*` | "All golf courses in Massachusetts": the agent may return up to 500 places instead of 100 | Same truth as the base query |
| Anthony's, 6 queries | `scripts/bench_anthony.py` | Year and change questions: five over New England (solar built 2018 to 2023, farmland to solar 2017 to 2024, forest lost since 2020, became developed since 2017, new golf courses 2017 to 2023) and solar farms in MA in 2019 | No truth exists for change (OSM says what stands today, not when it was built). A row passes when the agent followed the v2 rules, showed at least one place, searched the asked regions, and the shown round has the asked years and direction. Reported: places shown and how many Haiku called yes on the before/after photos |
| Behaviour, 15 prompts | `scripts/live_prompts.py` | Follow-ups, routing, files (the CP3 set) | The v2 rules only |

One runner for all of them: `scripts/bench.py run <site> --prompts <set> --repeat N --wandb`. The agent is not
deterministic, so every query is repeated and a change counts only when it is larger than the spread between
repeats (about 0.1 for most queries, 0.3 to 0.5 for military and landfill). Cost: about \$0.25 and 2.5 minutes per
query on the quality set.

## How Weights & Biases was used

Each benchmark run is one W&B run in `earthgrep/earthgrep-bench`, opened before the first prompt.

- **Config** ties the numbers to what produced them: site, build (git sha), label, prompt set, prompt version (hash
  of the prompt files), truth version (hash of the truth manifest), repeat count and the site's feature flags.
- **Live**: one point per finished prompt (pass, precision, recall, recall ceiling, seconds, cost, running macro
  means and spend), so a run that goes wrong is visible after a few prompts instead of after an hour.
- **At the end**: summary (macro P, R, P-yes, pass rate, cost, minutes), a table with one row per query and repeat,
  and `run.json` + `results.jsonl` as an artifact.

What it did for us in practice: the first baseline died at 45 of 60 prompts with nothing on disk (the lab's Redis ran
out of memory) and its rows were recovered from the W&B history; each change below is one or two W&B runs compared
with the run before it on the same truth version; and the run ids in the experiment log let anyone open the exact
rows behind a number. The keep or drop decisions themselves were made from `bench.py compare` and from reading the
stored job events, not from W&B charts.

Runs: baseline `tpbqua49`, seeds `pnh06zs9`, censorv2 `de3wfnyp`, final `lj7l03bx`, e2offmil `bcrr4abx`, showfix
`32nm0n2p`, resultbox `khsuptoe`, hideno `vaf3q3px`, anthony `7s6ot7n1`.

## What changed in the agent

Seven changes were tried. Six are on; one was measured, turned off and removed.

| # | change | where | evidence | state |
|---|---|---|---|---|
| 1 | Censored imagery counts as evidence at sensitive sites (checker prompt v2, one wider second look, lenient for trusted-source examples) | `v2/prompts/check_system.md`, `v2/checker.py`, `v2/tools/checking.py` | Accepted examples: nuclear FR 24 % to 53 %, military FR 3 % to about 20 %; look-alikes accepted 0 of 44 | on |
| 2 | Image chips up to 4 km wide for large outlines (was 2 km) | `chips.py`, `imagery.py` | Large airports and bases are now accepted as examples; measured together with 1 | on |
| 3 | OSM example candidates picked nearest the concept's typical size | `v2/tools/find_examples.py` | Lowered precision on solar MA (0.78 to 0.71) and data centers VA (0.49 to 0.27); off restores both | **removed** (code in commit e89d8cb) |
| 4 | "All x in y" sets 500 potential results | `v2/docs/set_scope.md` | all_golf_ma recall 0.21 to 0.63 | on |
| 5 | `finalize()` keeps the round the agent chose to show (bug: code showed the latest round over it) | `v2/tools/show.py` | 4 queries x 2: macro P 0.44 to 0.68, rows showing nothing 4 of 12 to 0 of 8 | on |
| 6 | The checker judges a search result's box as a part of the thing, not as the whole thing | `v2/prompts/check_system.md`, `v2/checker.py` | Airports CO: yes on true results 13 % to 74 %, recall 0.08 to 0.29 at P 0.94 | on |
| 7 | The default view hides `likely_no` places as well as `sure_no` | `v2/tools/show.py`, `agent_schemas.py`, `frontend/src/app2/results.ts` | 60 stored rows rescored: P +0.07, R -0.02, 29 % fewer places. Lab, 4 queries x 2: P 0.57 to 0.70, R 0.19 to 0.14 | off: reverted before the merge to `main` (11 Nov), since it makes the default view stricter and Linus's rule is results over precision; 4683c2b holds the change if he wants it |

## Where the numbers stand

20 quality queries, macro means:

| build | how measured | P | R | P-yes |
|---|---|---|---|---|
| Baseline (`8bb624b`, 9 Nov) | lab run, 20 x 3 | 0.50 | 0.12 | 0.79 |
| Changes 1 to 4 (`77e3e02`, 10 Nov) | lab run, 20 x 3 | 0.46 | 0.13 | 0.76 |
| + change 5 | the same 60 jobs rescored on the agent's own show | 0.52 | 0.17 | |
| + change 7 | the same 60 jobs rescored without `likely_no` | 0.59 | 0.15 | 0.78 |

**The current build has not been run on the full set.** Changes 3 (off), 5, 6 and 7 were each tested on four queries
with two repeats, and 5 and 7 by rescoring stored jobs. The best estimate for today's build is P about 0.59 and R
about 0.15 against 0.50 and 0.12 at the baseline, with change 6 not included in that estimate. A full 20 x 2 run
(about \$10 to \$12, two hours) would settle it.

What the benchmark says about the agent beyond these changes:

- Recall on the base queries mostly measures k = 100: Massachusetts has 340 golf courses and the agent shows about
  90. With "all" the ceiling becomes the 250-place cap of the show tool.
- Haiku is right when it says yes (P-yes about 0.8) on every concept where the search works.
- Four queries fail in the search itself, not in the examples or the checker: prisons TX, campgrounds VT and FR
  (canopy), wastewater NJ. Nuclear FR now gets good examples and the 40 m search still returns industrial estates.
- Precision is a lower bound: a real site missing from OSM counts as a miss (`benchmark.md`, blind spots).

## Anthony's benchmark, first run

Lab run `anthony` (11 Nov, site build 722deb7 = `agent/seeds` with `main` merged, 6 queries x 2, \$1.76, 14.3 min,
W&B `7s6ot7n1`). 11 of 12 rows pass. Every row searched the asked regions with the asked years and direction, and
the farmland query used a second search for the earlier thing (`was`). "Yes" is Haiku's label on the before/after
photos, not a checked truth.

| query | scope the agent set | results checked, yes (per repeat) | shown | s | \$ |
|---|---|---|---|---|---|
| Solar farms built between 2018 and 2023 | New England, 2018 → 2023, gained | 96 of 102, 90 of 100 | 95, 89 | 25, 48 | 0.08, 0.16 |
| Farmland converted to solar between 2017 and 2024 | New England, 2017 → 2024, gained, `was` farmland | 78 of 100, 75 of 100 | 79, 75 | 86, 47 | 0.18, 0.18 |
| Forest lost since 2020 | New England, 2020 → 2025, lost | 63 of 108, 57 of 102 | 63, 57 | 78, 75 | 0.16, 0.08 |
| Became developed since 2017 | New England, 2017 → 2025, gained | 64 of 100, 46 of 100 | 65, 48 | 75, 67 | 0.16, 0.08 |
| New golf courses built between 2017 and 2023 | New England, 2017 → 2023, gained | 0 of 100, 1 of 100 | 4, 100 | 76, 204 | 0.19, 0.19 |
| Solar farms in MA in 2019 | Massachusetts, 2019 | 95 of 100, 95 of 100 | 88, 88 | 45, 30 | 0.15, 0.15 |

- Five of the six answer in one round, in about a minute and for \$0.08 to \$0.19: a third of the time and about
  half the cost of a quality-set query.
- New golf courses: the agent found none and said so ("I found no confident matches"; what came back was housing,
  school fields and lots). That may be the true answer; nobody has checked whether a course opened in New England
  in those years. Repeat 0 showed the 4 unsure places, repeat 1 showed all 100 of round 1 with filter `all`.
- The one failed row is golf, repeat 1, on a rule and not on the answer: "refine round direction has 64 numbers,
  want 65". A refine round of a change search stores a 64-number direction and `v2/evals/rules.py` expects 65. One
  of the two is wrong on `main`; not fixed here.
- Not measured: whether the yes places are right. The yes shares above say only that Haiku saw the change on the
  photos it was given.
- The first launch (W&B `c7o3n1ig`) crashed after one job on a `bench.py` bug (fixed in 144ffd5) and left an empty
  run.

## Getting this into main

- `agent/seeds` has `main` merged in (11 Nov, 1ec8079). The only conflict was `docs/decisions.md` (D37 and D38 next
  to D39). On the merged tree: ruff, format, ty and the lock check pass; pytest 1057 passed, 2 failed, both in
  `src/search/tests/test_mirror_cache.py`, which is identical to `main` and fails on macOS only (hole punching);
  frontend typecheck, lint and 217 tests pass.
- GitHub Actions is red on every PR for a reason outside the code: "The job was not started because recent account
  payments have failed or your spending limit needs to be increased" (jobs end after 2 seconds).
- Two PRs are open and stacked: #260 `bench/quality` to `main` (conflicts with `main` in `docs/decisions.md`) and
  #268 `agent/seeds` to `bench/quality`. Pointing #268 at `main` merges both at once without conflicts.
- W&B on `main` after the merge: `wandb` is in the root dependency group `bench` (`uv sync --group bench`), not in
  any image; `bench.py run --wandb` tracks live; `bench_wandb.py <run dir>` uploads a finished run. `main` already
  tracks the k-means retrain in the W&B project `earthgrep-kmeans` (D39); the agent runs go to `earthgrep-bench`.

## Open

- A full-set run on the current build (above).
- military_nv: the truth holds NAS Fallon as points only and counts ranges, which the concept card does not describe.
- solar_tx is checked on 2022 NAIP images for a 2025 search.
- Refine is bimodal: 36 of 86 refine rounds had fewer truth hits than the round before (measured before change 6).
- Change queries have no truth. Anthony's NAIP checks (`experiments/multiyear-ne`) are the nearest thing to one.
