# Years and change queries in the v2 agent (multiyear plan, step 4)

**Built 5 Nov 2026 as D35 (`docs/decisions.md`), with Linus's changes: `set_scope(kind=newest|older_year|change)`,
the whole-world change store instead of New England layers, a change round as `search(type="initial")` on a change
scope, the second concept as `search(was=...)`.** Original proposal, 30 Oct 2026 (Anthony): It amends D25 ("year 2025 only") and replaces step 4 of
[`../multiyear-new-england.md`](../multiyear-new-england.md), which was written for the MS2 harness (`set_plan`,
`HttpSearch`). Nothing here is built yet. Decisions the team has to make are marked **[open]**.

## Where we start

| Piece | State on main (30 Oct) |
|---|---|
| Evaluation (plan §6) | Years join cell by cell over New England. The change ranking beats a plain year-B search (go/no-go §6.5). Deforested since 2020: 91 % of the top 1,000 cells; became developed since 2017: 85 %; farmland to development: 10 %. |
| `/v1/search` with an older `layer` | works for every layer: local ones from disk, others from S3 on demand. Polygon masks and `/v1/lr` need the layer on local disk. |
| `/v1/change` (#81) | gained or lost between two layers, with optional conditions ("was farmland"); New England 2018→2023 in 3.7 s. Off unless `EARTHGREP_CHANGE=1`; both layers must be on local disk. |
| v2 records | `Search`, `Scope`, `Round`, `RoundData` already carry `year` (always 2025). `SearchType.historic` and `CantAnswerReason.change_over_time` are reserved. |
| v2 code | `example_mean` reads examples at `scope.year`, but `initial_scan` and the refine scan send `layer_name(resolution)`, i.e. 2025, whatever the scope says. `set_scope` has no year input and refuses change over time. |
| Search box | holds only 2025 locally. New England 2017–2024 would add 62 GB, plus 1.3 GB of `/v1/change` row index per year. |

## What a user can ask

| Kind | Example | How it runs |
|---|---|---|
| One older year | "solar farms in Rhode Island in 2019" | the usual loop on `l40-2019` |
| Change, one concept | "solar farms built in New England since 2018", "forest lost in Maine since 2020" | examples → a `change` round on `/v1/change` |
| Change, two concepts | "farmland converted to solar since 2018" | as above, plus a condition from a second set of examples |

## Proposal

### 1. The scope carries the years

- `set_scope` gets `year: int | None` (one year; None = 2025) and `change: ChangeAsk | None` instead of the boolean
  `change_over_time`. `ChangeAsk` = `{year_from, year_to, direction: gained | lost, was: str | None}`: `was` names
  the second concept of a two-concept question ("farmland"). "Since 2018" means `year_from=2018`,
  `year_to=` the newest year.
- Code checks the years, not the model: each year must be a layer the box serves (2017–2025). A change query must have
  both layers on local disk for every region in scope. Otherwise `not_possible` with a reason that names what is
  possible ("change queries cover New England for now"). **[open]** New England only at first, behind a flag
  `AGENT_MULTIYEAR` (off by default, like `AGENT_POLYGONS`).
- `Scope` gets `year_from` next to `year` (= `year_to` for a change). The scope line reads
  "Maine · 2020 → 2025 · 40 m"; `search_line` the same. The final message names both years.
- A polygon mask is built per layer (`/v1/scopes` takes `layer`). For a change it is built for the anchor layer.
  `/v1/change` takes no `scope_id` yet: add it, or keep change queries to whole regions at first. **[open]**

### 2. Examples must have existed in the year searched

OSM and Wikidata describe the ground today. A solar farm built in 2022 is not a solar example for 2019, and the
mean of examples would drift towards whatever stood there before. The evaluation used seeds that already operated
before 2017.

- For a scope year Y < 2025, `find_examples` (or the search tool, before averaging) reads each accepted example's
  vector in Y and in 2025. It keeps an example only if the two agree: cos ≥ 0.90, the level where visible change
  starts on NAIP (plan §6, drift gallery). Dropped examples are reported ("3 of 12 examples were built after 2019"),
  and G2's ≥ 3 counts the kept ones.
- For a change query the same test runs between `year_from` and `year_to`: the examples are things that already were X
  in A. That is what "the concept looks the same in both years" needs.

### 3. A change round

- New search type `change`; it fills the reserved `historic` slot, which is renamed. **[open]** The name.
  `search(type="change")` runs one round:
  1. `q` = the normalised mean of the kept examples in `year_to` (`example_mean` at that layer), as in the
     evaluation.
  2. Lines: `line_Y` = the 10th percentile of `q · v` over the examples' cells in year Y (`/v1/vectors` with
     `return_cells`, up to 20 cells per outline, at each layer). This is the calibration the evaluation used
     (plan §4 step 3, `gonogo.line`).
  3. `POST /v1/change` with `q`, both layers, `direction`, both lines, the regions and `k_sites` = potential
     results.
  4. Results are stored like any round: places, ranks, `similarity` = the change. `Round` records `year_from`,
     `year_to` and the two lines.
- Two concepts: the agent runs `find_examples` a second time for the `was` concept, with a role `condition`. Its
  examples are kept only if they were that concept in `year_from`. The round adds the condition
  `{vector: mean in year_from, layer: from, min: its 10th percentile}`. Measured on New England 2018→2023:
  farms built on farmland in the top 100 went from 4 to 13 (plan §6.10).
- Refine (LR) on a change round: not at first. The `search` tool answers `refine` on a change search with "not
  available for change queries yet". **[open]** Later, LR could fit on the year-B cells of checked results and rerun
  the change with the fitted direction.
- Deforestation-type questions: in the evaluation (T4, 2020→2025) the plain `1 − cos(v_A, v_B)` beat the forest
  concept.
  - Top 10,000 precision: 82 % for plain change, against 74–77 % for the forest score change.
  - Recall at |P|: 40 %, against 16–28 %.

  A `lost` round on forest examples is the agent-native form and is usable. A generic mode in `/v1/change` would be
  better for forest loss but cannot use the cluster plan (every cell must be read in both years). **[open]** Add it
  for New England-sized scopes later.

### 4. Checking change results

Haiku checks one image per place. For "built since 2018" the right check is "X in the later image, not in the
earlier one". That needs year-matched imagery (plan step 5: a NAIP index that keeps every campaign, and a before /
after chip).

- Until step 5 lands, check the later image only ("is it X now"), and say in the final message that the check did
  not compare years. The change ranking already selects things that are new.
- `checker.OLD_IMAGE_YEARS` compares the image year with `YEAR`. It should compare with the scope's year.
- New England NAIP stops at 2023 (plan §5.1). Results that changed in 2024–2025 have no aerial "after" photo, so
  Sentinel-2 is the fallback.

### 5. Single older year

Mostly plumbing once §1 and §2 exist:

- Pass `scope.year` everywhere a layer is named. Today `initial_scan` and the refine scan send 2025.
- LR and masks need the layer on local disk. With New England years on the box that covers New England.
  Elsewhere, an older year is searchable through S3 without masks or refine. **[open]** Allow that, or keep older
  years to New England too. Nobody has measured an initial scan from S3 at state size. **[verify]**

### 6. Prompts, gates, evals

- System prompt and `set_scope` doc: replace "Only 2025 can be searched" with what is possible (years 2017–2025;
  change queries in New England), and how to fill `year` and `change`. Bump the prompt version.
- G4's round fingerprint adds the years. G2 counts examples that existed in the year.
- `evals/rules.py`: "year always 2025" becomes "year is a served layer, and the round's years equal the scope's".
- New policy cases and live prompts:
  - "solar farms in Rhode Island in 2019";
  - "solar farms built in New England between 2018 and 2023";
  - "forest lost in Maine since 2020";
  - "farmland converted to solar in Massachusetts since 2018";
  - "new solar farms in Texas since 2020", which is not possible (outside the change area) and should still say what
    is possible.

## Contract changes (one `contract:` PR first)

| Contract | Change |
|---|---|
| P01 `agent_schemas` | `Scope.year_from`; `Round.year_from`, `Round.lines`; `SearchType.change` (replaces `historic`); `ScopeData` / `RoundData` carry both years; `CantAnswerReason.change_outside_area`; a `ChangeAsk` model; `YEAR` stays the default |
| P02 `schemas` | `SetScopeIn.year`, `SetScopeIn.change` (drop `change_over_time`); `FindExamplesIn.role` (`concept` / `condition`); `SearchIn.type` accepts `change` |
| P07 `search_v2` | `ChangeRequest` / `ChangeResponse` move from `earthgrep_search.app` into `earthgrep.search_v2`, so the agent's client and `FakeSearch` share them. `/v1/change` may take `scope_id`. |
| P05 API / P06 fixtures | events and chat detail carry `year_from`; a fixture of a change round; `openapi.yaml` and `schema.d.ts` regenerated |

## Order

1. **Contract PR** (P01, P02, P07, P05 above), with fakes: `FakeSearch.change`.
2. **Single older year** (§1 `year`, §2, §5): pass the scope's year to every layer, add the "existed in Y" example
   filter, update the prompt and evals. Deploy the New England layers for 2017–2024 on the box (Linus).
3. **Change, one concept** (§1 `change`, §3, §4 later-image check). Turn on `EARTHGREP_CHANGE=1` on dev, live
   prompts on dev.
4. **Two concepts** (§3 condition examples).
5. Plan steps 5 (year-matched imagery, before/after chips) and 6 (frontend year badge, before/after view).

Steps 2–4 each fit the v2 rule of PRs under 500 lines with tests and an offline path. The plan's dates (steps 3–6
by 10 Nov, freeze 11 Nov) hold only if step 2 starts right after the contract PR.

## Known limits (from the evaluation)

- **Solar change windows ending in 2025 are weak.** 2020→2025 put 5 new USPVDB farms in the top 100, against 24
  for 2018→2023. Forest loss 2020→2025 worked (91 % of the top 1,000 cells), so the 2025 layer is not broken in
  general. **[open]** Why.
- **A seed-mean solar vector is close to big flat roofs.** The change ranking keeps real new construction, and the
  check has to reject the non-solar part.
- **Farmland is a weak concept** (T6). As a condition it still helps solar.
- **OSM examples are current.** §2's filter drops examples that did not exist yet. A thing that was demolished
  has no example at all.
