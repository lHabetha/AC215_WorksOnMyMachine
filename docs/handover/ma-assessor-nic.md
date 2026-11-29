# Assessor mode: intro and handover for Nic

Written 29 Nov 2026, updated about 1:40 PM ET, for Nic and his coding agent. It has three parts: what exists (section 1), how to test
it and judge its quality (sections 2 and 3), and how to keep building it (sections 4 to 7). Times are Boston time (ET).

**For the agent:** read this file, `CLAUDE.md` and [`../agent/massachusetts-dev.md`](../agent/massachusetts-dev.md) (Nic's access, the
merge workflow, the rules). Then read [`../assessor/CONTRACT.md`](../assessor/CONTRACT.md) and
[`EVALUATION.md`](../../experiments/ma-assessor/EVALUATION.md). Check the live state before you act: the numbers here get old. When this
file and the code differ, the code is right.

## 1. Quick intro

**What it is.** A tool for Massachusetts town tax assessors. It compares MassGIS's aerial photos from spring 2023 and
spring 2025, property by property. It finds changes that can raise the assessed value: pools, decks and patios,
garages and sheds, additions, new houses, solar panels and more. It uses only MassGIS photos, tax parcels (without owner
names) and building outlines. It does not use AlphaEarth.

**What you can do:** type any Cape Cod address to see both photos, the lot line, a short summary with a rough size,
and how sure the tool is. Or ask about an area ("properties in Hyannis that built a pool") to get a ranked list on a map. You can
mark each result, export a list to CSV and print a property.

**How it finds changes:**

1. **Pointers** say where to look. They come from a first look at the whole property by Claude Haiku (about a third
   of Barnstable), from building outlines that MassGIS drew from its 2025 photo (all 15 towns), and from a mix of classic and
   trained models without an LLM (the rest of Barnstable is live. Results for the other 14 towns are saved, but not live).
2. **A close-up check** decides. A Claude Opus agent compares both years up close, answers, and traces the outline. The
   size comes from that outline.
3. **A calibration** (fitted on labelled properties) turns each answer into a probability. 0.6 or more is "likely",
   0.2 to 0.6 is "possible", and less is not shown.
4. **The results are built in advance** into a read-only release (SQLite and photo packs on S3). The app only reads it.

**Where it stands:**

| | |
|---|---|
| Live | https://dev.earthgrep.com/assessor (dev only). `infra/aws/app/dev.env` names the release. It is **off on app.earthgrep.com**, and turning it on is Linus's decision |
| Release `ma-20261129g` | 2,529 likely changes, 378 possible, 7,865 "no visible change", 150,146 not checked, out of 160,918 properties. In the 14 towns outside Barnstable, only new building outlines have been checked, so "pools in Chatham" finds 0. Release h is not built yet (section 6) |
| "Likely" is right | **99 %** (97 to 100 %) on the TEST half: 349 properties, all in Barnstable |
| Changes it finds | **only 48 %** (37 to 59 %) on TEST, even where the whole property had a first look. Elsewhere it misses more |
| "No visible change" is right | 90 % (86 to 93 %): about 1 in 10 of those properties does have a change |
| Size | median error 10 %, 78 % within 30 %, but one in ten is off by 89 % or more |

**Be careful with these numbers.** Claude models made the labels, the third look at disputed findings and the checks, so
they can share mistakes. **No person has checked the results in a systematic way yet, and nobody has been on site.** A blind test
by a person (section 3) is the most useful thing you can do first.

## 2. Try it (10 minutes)

1. Sign up on https://dev.earthgrep.com with your own email, and confirm it from the mail. Assessor mode needs a confirmed email.
2. Click **Assessor** at the top, or open https://dev.earthgrep.com/assessor.
3. Try these addresses:
   - `49 Brant Way, Hyannis`: a new pool and a larger patio
   - `25 Shorey Road, Hyannis`: a new pool under a cover
   - `940 Putnam Avenue, Marstons Mills`: a new pool from a **spot check**. The app says that it did not check the whole property.
   - `328 Pheasant Hill Circle, Cotuit`: no visible change
   - Any other Cape address, also typed badly. Most show "Not checked yet", but always with both photos.
4. Try these questions: `properties in Hyannis that built a pool`, `biggest additions in Barnstable`,
   `new houses in Chatham`, `sheds over 200 sq ft`, `decks in Centerville likely only`.
5. Try the divider, side by side and flip views, the outlines switch, the review buttons (keys 1 to 3), CSV export and printing. Try it
   on a phone too.

**What the words mean:** "likely" and "possible" come from the calibrated probability. "No visible change" needs a first look at
the whole property and a close-up check of every pointer at 50 or more. **"Only likely spots were checked"** means that
nobody looked at the rest of that property. "Not checked yet" says nothing about changes.

## 3. See how good it is for yourself

### A blind test (best; about 30 to 60 minutes)

You judge the photos first, without the tool's answer. Then a script compares your answers with the tool's. It picks random
properties that are **not** among the 700 labelled ones. You need Python 3.12 or newer and an AWS login. Run it from the
repo's root:

```bash
export AWS_PROFILE=earthgrep
python3 experiments/ma-assessor/eval/blind_test.py make ~/blind-test --per-group 20 --seed 7
# Open ~/blind-test/index.html, judge all 80 properties and click "Save answers". Do not open key.json, and do not look the
# properties up in the app first. Then:
python3 experiments/ma-assessor/eval/blind_test.py score ~/blind-test ~/Downloads/answers.json
```

- There are four groups of 20: likely with the whole property checked, likely from a spot check, possible, and no
  visible change. `--town Barnstable` keeps it to one town. The first run downloads about 240 MB.
- The result shows how often you agree in each group, with a 90 % interval, and lists every disagreement with a link to
  dev. Look at each one again: you can be wrong too.
- 20 per group only finds big problems. Use more for tighter numbers, or let a second person judge the same folder.
- **What it does not measure:** the shares are per group, so they are not weighted to a town. It does not measure
  recall (the share of all changes that the tool finds). The "no visible change" group only shows how often that answer misses a change.
- An agent that judges the photos is useful, but it is not an independent check: the labels came from Claude too. So let a
  person judge them.

### Reproduce the published numbers (2 minutes, no AWS)

```bash
cd experiments/ma-assessor/eval
uv run --no-project --python 3.12 --with numpy --with shapely \
  python score.py labels/final.jsonl results/product_pred.jsonl --split test --min 60
```

The first line should say `P 0.99`, `R 0.48` and `AP 0.61` for any change. Those predictions are the same in releases f and g.
`results/final_test.json` has every method. The CPU methods are in `../ml/results/final/`.

**TEST has been used.** It was scored once with the frozen method. Re-scoring the same predictions is fine. Do not tune on
it, and do not call a new method's score on it a fair test. Use DEV for development, and label new properties for a new test.

### Things to try to break

- Covered pools (dark rectangles), above-ground pools, and decks under trees.
- Deep shadow. The sun was on opposite sides in the two flights, so shadows point the opposite way.
- Findings at the lot line: the summary should say that they cross it.
- Very large lots. They can have up to 8 views, each 120 m wide, mostly around their buildings, so far corners may not be in any view.
- Condos and lots with several assessor records, and "0 Main St" or missing house numbers.
- Sizes: compare a few outlines with a real measurement.
- Questions with two kinds, size limits or wrong place names. For now, rules read the question, because the Anthropic
  workspace is at its usage limit. **The Claude reader has never run with the real API.** Test it when the API is back.

## 4. Where things are

| Part | Path |
|---|---|
| Data and API contract (change this first) | [`docs/assessor/CONTRACT.md`](../assessor/CONTRACT.md) |
| API | `src/api/earthgrep_api/assessor*.py`. `assessor_release.py` loads a release, `assessor_reviews.py` stores reviews in Postgres, and `assessor_llm.py` reads questions |
| Addresses, questions, record texts, SQLite queries | `src/common/earthgrep/assessor/` |
| Interface | `src/frontend/src/assessor/`, mock data in `src/frontend/src/mocks/assessor/` |
| Tests | `src/api/tests/test_assessor_*.py`, `src/common/tests/test_assessor_*.py`, and the tests next to the interface code |
| Pipeline | `experiments/ma-assessor/` (each script's first lines say how to run it) |
| Labels, scoring, the TEST results, the blind test | `experiments/ma-assessor/eval/` |
| Models without an LLM (A, B, D, E, the mix) | [`experiments/ma-assessor/ml/`](../../experiments/ma-assessor/ml/README.md) |
| Scripts for the server, close-up sheets and releases, and the checkers' rules | [`experiments/ma-assessor/ops/`](../../experiments/ma-assessor/ops/README.md) |
| Which release dev uses | `infra/aws/app/dev.env` (`EARTHGREP_ASSESSOR_S3`) |
| Why it is built this way | D47 in [`decisions.md`](../decisions.md) |
| What happened, costs and open points | [`ma-overnight-report.md`](ma-overnight-report.md) |

**The code is on GitHub, but the big data and the working files are not.** They are in
`s3://earthgrep-data-094028239533-usw2/`:

| S3 path | What |
|---|---|
| `massgis/assessor/ma-*/` | releases (`assessor.sqlite`, `manifest.json`). Old ones stay, so you can go back |
| `massgis/assessor/photos-v1/` | the photo packs that the releases share: 269 files, 47 GB |
| `massgis/raw/` | the original MassGIS photo archives |
| `research/ma-night/base-v1/` | parcels, records and building outlines. They have no owner columns |
| `research/ma-night/final-v1/` | the photo index, the flight offset map, the photo tile list, and the work-folder snapshots (`work-*.tar.gz`: all checks, pointers and calibrations) |
| `research/ma-night/ml-weights-v1/` | trained model weights, with checksums |

Treat `research/ma-night/` as read-only. The scripts in `ops/` write to your own `research/ma-<your name>/`.

## 5. Run it on your laptop

| What | How |
|---|---|
| Interface with invented data, no login | `cd src/frontend && npm ci && npm run dev:mock`, then open http://localhost:5173/assessor (password `dev`) |
| Your interface with dev's real data | `cd src/frontend && npm ci && EARTHGREP_DEV_BACKEND=https://dev.earthgrep.com npm run dev`, then open the same page and sign in with your dev account. Without the variable, it uses the **live app's** API. Reviews you save go to dev |
| Assessor tests | `uv run pytest src/common/tests src/api/tests -k assessor` (the database tests are skipped without Postgres) and `cd src/frontend && npx vitest run src/assessor` |
| Checks before a merge | `make ci-local` and `make ci-frontend` |

On Linus's Mac, `make ci-local` ends with one known failure, `test_prune_builds`: its script uses `df --output`, which macOS does
not have. It also fails there on unchanged `main`. Nobody has shown that it passes on Linux. Please check that before the MS4
cut (Mon 1 Dec, 10 PM ET).

## 6. Keep building

### Change the app

Make a branch from the newest `main`, open a draft PR, run the checks and squash-merge. Dev deploys itself in about 10 minutes. If the API
changes, update `CONTRACT.md` and `docs/ms2/api/openapi.yaml`, then run `npm run gen:api` in `src/frontend`.

### Add results

[`ops/README.md`](../../experiments/ma-assessor/ops/README.md) has the steps: start a server, restore the data, make check sheets,
run the agents, build the release on the server, publish it, and change `dev.env` in a PR. **It costs money and Claude usage.** The
server is about $3.23 an hour. On 29 Nov, 2,769 close-up checks took about 6 % of Linus's weekly Claude usage. Agree on the limits
with Linus first.

### Finish release h (agree with Linus first)

Everything you need is saved. **Nothing is running.** Section 5 of [the report](ma-overnight-report.md) has the numbers.

- **Checks:** the snapshot `work-20261129-1325.tar.gz` has all the checks, p1 to p11. Sets **p9, p10 and p11 are not live yet**.
- **Model mix:** the results for all 153,681 views are in `research/ma-night/mix-v1/` (`fused_b.jsonl.gz` and `fused_cape.jsonl.gz`).
- **Code:** start from the branch `feat/assessor-7` (the pool fix: `fused_pointers.py`, `pool_followup.py`,
  `pool_merge.py`). Merge the newest `main` into it, run the checks, and open a PR. It has none yet.

1. Pointers were picked from 89,312 of the 135,453 views in the other towns. To find the 46,141 that are left, take the views in
   `fused_cape.jsonl.gz` that are not in the three earlier pulls (`research/ma-night/up/cape-a-*`, `cape-b-*` and
   `cape-c-*`).
2. Run `fused_pointers.py` on them with `--min 0.2 --skip $MA_HOME/cand/eval_ids.txt`. Unpack
   `research/ma-night/final-v1/photos-all.jsonl.gz` for the photo list, and use `cand/done_all4.jsonl` and `cand/p11.jsonl` as the
   places that are already done. Then run `ops/mix_select.py`. **Use a new id prefix** (c, m, o, x, y and z are taken).
3. Check them as a new set, p12. Then run `pool_followup.py` on sets p9 to p12, remove pools that are already confirmed with
   `pool_merge.py`, and check what is left.
4. Build `ma-<date>h` from `p1` to `p7` and `p9` to `p12`, plus any new pool set (**never `p8`**). **The 700 evaluated properties
   must be the same as in release g** (`eval/results/product_results.jsonl`), or the published numbers no longer describe the product.
5. Publish it, change `dev.env` in a PR, check it on dev, and update the numbers in this file and the report. Stop your server.

If time or Claude usage is short, skip steps 1 to 3 and build the release with p9, p10 and p11.

### Run the first look on more properties (needs the Anthropic API)

This is what gives properties a "No visible change" answer. The workspace reached its usage limit on 29 Nov and gets access again on
**1 Dec** (the message gave no time zone). **Do not use the fallback key to get around that limit:** it is the backup for
the live app. About 17,900 Barnstable properties (18,200 views, about $9) and 133,000 in the other towns (136,000 views, about
$68) have no first look. The close-up checks after it are the bigger cost. Check the price, ask Linus, and start
small. These are the settings of the first look that is live now:

```bash
# On the server, after ops/box_restore.sh. ids.txt has one parcel id (LOC_ID) per line:
cd /nvme/code
/nvme/env/bin/python export_views.py /nvme/ids.txt /nvme/views --outline --px 1120 --fine
/nvme/env/bin/python presign.py /nvme/views research/ma-<your name>/views-v1 6   # use a new S3 folder every time
# Copy /nvme/views/links.jsonl to your laptop through your S3 folder (its links open the pictures for up to 6 hours).
# On your laptop, with the key from a file outside the repo (mode 600, never printed):
( set -a; . ~/.earthgrep/anthropic.env; set +a
  $MA_PY experiments/ma-assessor/vlm_batch.py links.jsonl first_new.jsonl --effort medium --est 0.00055 --max-usd 5 )
$MA_PY experiments/ma-assessor/candidates.py cand_new.jsonl first_new.jsonl --min 50 --prefix n1
```

- The default model is `claude-haiku-5-5`. Use the Batch API for bulk work, and at most 8 direct calls at a time. On
  29 Nov, 80 parallel calls reached the limit that app and dev share.
- The batch must finish before the links stop working. The links can stop earlier than 6 hours, because they end with the server
  role's session.
- `ops/release.sh` reads its first-look answers from `$MA_HOME/cand/first.jsonl` and its pointers from `$MA_HOME/cand/m020_50.jsonl`. Back
  up both files, then add the new rows to them. `first.jsonl` needs only `parcel_id`, `view` and `answer`. Add every new pointer at
  50 or more, also before its close-up check is done: the release uses that list to keep a property "not checked"
  while a pointer is open. **If you leave pointers out, properties can get a false "No visible change".**

### What to do next, in this order

1. **A blind test by a person** (section 3), and then one by a real assessor. If the results differ a lot from the
   published numbers, fix that before adding coverage.
2. **Find more changes.** The tool misses about half of them, including many decks, outbuildings and solar panels. Work on DEV.
   One untested idea: also use the model mix as a pointer where a first look did run. A fair test needs new labels.
3. **The first look for all of Barnstable, then the other towns.** Only then can the tool answer "No visible change" there.
4. **A close-up check that runs unattended and has an API price.** The checks used agents on Claude subscriptions. The nearest
   measured API method, a Sonnet close-up check, had a precision of only 0.63 on TEST at its DEV threshold.
5. **Before a sale:** let legal look at the model weights. The model mix picks places to look, and its networks started from
   weights trained on ImageNet ([licences](../../experiments/ma-assessor/ml/README.md#licences)). Also ask
   assessors which changes matter most, and check whether town records say if a change is already known.

## 7. Rules and traps

**Rules** (more in [`massachusetts-dev.md`](../agent/massachusetts-dev.md)):

- **Never delete or overwrite anything in S3.** Use a new name every time. Never build a release under an old name.
- **No owner names** anywhere. Read only the columns that `build_parcels.py` keeps.
- **MassGIS's `parcel_backup/` folder** can be read by anyone, but it holds internal database backups. Do not use it.
- **MassGIS photos only.** Do not build this product on Esri, Google or Mapbox photos (licences).
- **No release to app.earthgrep.com,** no untargeted `pulumi up`, and no hardcoded searches. Never print a secret.
- **Show uncertain results,** but rank them lower and mark them.
- Stop your server when you are done. Only stop a server that you started.

**Traps that cost us time:**

- **Spot checks are not full checks.** They must never count as checked or lead to "No visible change".
- **Check ids must be new in every set.** Pointer numbering starts at 0 in every run. Once, 22 ids would have clashed
  and mixed up the results. `ops/check_ids.py` now stops that.
- **Never use set `p8` in a release.** It is a measurement on DEV. The 700 labelled properties should also stay the same
  between releases, or the published numbers no longer describe the product. Releases f and g are identical for all 700.
- **One offset map for the two flights** (`shift_field.py`). An offset measured per property is fooled by the shadows.
- **Check every copy from S3.** Some downloads failed at random with credential or region errors. One missing photo
  would have turned part of a map tile black. `box_restore.sh` now tries three times and stops at a failure.
- **Start long server jobs detached and on their own line** (`ops/README.md`). Otherwise the Session Manager timeout can
  stop them.
- **Agents that work at the same time need their own folder** for temporary files.
- **The model mix is slower on a server than the Mac estimate said:** about 5.9 CPU seconds per view, or about 10 views a second on
  64 vCPU. All of Cape Cod takes about 4 hours.
- **GitHub Actions has no minutes until 1 Dec,** so its checks show as failed. The local checks count.
- **Ask Linus before you start close-up checks, servers or a data release.** His session is paused with release h half
  done (section 6), and two people should not do the same checks.
- **A check saves one change per place.** When a new pool has a new terrace around it, sometimes only the terrace is saved.
  Run `pool_followup.py` (branch `feat/assessor-7`) after new checks. The same gap can affect other kinds, and nobody has
  measured that.

## 8. A prompt to start your agent with

```text
Read docs/handover/ma-assessor-nic.md completely, then CLAUDE.md, docs/agent/massachusetts-dev.md,
docs/assessor/CONTRACT.md and experiments/ma-assessor/EVALUATION.md. Check which release dev uses and what changed on main
since the handover. Do not change anything yet, and start no servers or paid calls.
1. Set up the blind test (section 3) for me, but never open key.json before I have judged all the properties.
2. Reproduce the published numbers. Explain in plain words what they say and what they do not say.
3. Use the app on dev like an assessor would. I will sign in. Write down what is confusing, slow or wrong.
4. After I have judged the blind test, score it. Look at every disagreement with me. Then suggest the three changes
   that would help most, with how we would measure each one. TEST has already been used, so do not tune on it.
```
