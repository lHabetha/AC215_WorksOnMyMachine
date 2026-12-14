# MS5: energy capacity for US power plants

Status, 14 Dec 2026: **live** on dev and app (release `v2026.12.14`, [`decisions.md`](../decisions.md) D49). The data
was loaded into the OSM database on 14 Dec (`energy-load 2026-12`, check "Gemini Solar Hybrid 690 MW", 25,092
plants in `energy_query`). Without the tables, an energy filter answers with a warning and shows the results without
capacities; nothing else changes.

A user asks "solar farms over 50 MW built after 2020 in Texas". The agent searches as always (set_scope with a
change since 2020, examples, search, check) and then calls `show(energy={kinds: [solar], min_mw: 50, built_after:
2020})`. `show` looks up every result of the round once in the OSM database, attaches the plant's capacity and build
year (EIA registry, OSM, or a footprint estimate for unregistered solar), and puts only the fitting results on the map.
The place panel lists plant, capacity, storage, build year and source; exports carry the same columns.

## To go live

1. Make the data file (public EIA/USGS files, about 5 minutes, reproduces the tested file exactly) and copy it to S3:
   ```bash
   bash infra/aws/osm/energy_fetch.sh data
   uvx --with geopandas --with pyogrio --with openpyxl --with shapely --with pyproj \
       python -I infra/aws/osm/energy_build.py data energy_us.gpkg
   aws s3 cp energy_us.gpkg s3://earthgrep-data-094028239533-usw2/osm/energy/2026-12/
   ```
2. Load it into the live OSM database once (every monthly rebuild loads it afterwards, phase `energy`):
   `infra/aws/ops/run.sh infra/aws/osm/energy-apply.sh`, then `infra/aws/ops/run.sh status energy-apply` (the log
   ends with "check: Gemini Solar Hybrid 690 MW").
3. Merge the PR and deploy as usual (agent worker, API, frontend). Order does not matter: without the tables the
   filter warns; without the new code the tables are unused.

### Load the data with the ops runner (no laptop needed)

A merged go-step `infra/aws/ops/go/<date>-energy-load` with the line `energy-load 2026-12` makes the data box build
the file in the uv image (`infra/aws/osm/energy-load.sh`, about 10 minutes), keep it in S3 and run
`energy-apply.sh` on it. The step's log ends with "check: Gemini Solar Hybrid 690 MW".

## Go live from a laptop (no ops runner needed)

Needs `aws login --profile earthgrep-mgmt` (account 094028239533) and push rights to the repo (the release pushes a
tag). Every step has its way back in the table below.

| Step | Command | Done when |
|---|---|---|
| 0. Look (read only) | `infra/aws/app/deploy.sh status` | shows what dev and app run (both `ac40540` before this feature) |
| 1. Load the data | `infra/aws/ops/run.sh infra/aws/osm/energy-load.sh 2026-12`, then `infra/aws/ops/run.sh status energy-load` | log ends "check: Gemini Solar Hybrid 690 MW" (~10 min) |
| 2. Dev | `infra/aws/app/deploy.sh dev` (deploys `origin/main`) | `https://dev.earthgrep.com/health` shows the new commit |
| 3. Test on dev | your own account: the energy query, a normal query, CSV export, reload the chat | as in "Test" below |
| 4. App | `infra/aws/app/deploy.sh release` (app gets exactly dev's commit, tagged `vYYYY.MM.DD`) | `https://app.earthgrep.com/health` shows the same commit |

Way back: app `infra/aws/app/deploy.sh rollback v2026.12.04` (the release app ran before); dev
`infra/aws/app/deploy.sh dev ac405404606ec8f4cf3b0cac3992cd096efb2f37`. If the ops runner is running, pause it
first with a go-step `auto-dev off` (PR #424 does both), or it deploys `main` to dev again at the next merge.

Test: "solar farms over 50 MW built after 2020 in Texas" shows Plant, Capacity, Built and Source in the place panel
and counts in the answer; "golf courses in Massachusetts" behaves and costs as before (~$0.16-0.18 a query); the CSV
export has capacity columns; reloading the chat shows the same places.

## Switch back (at any point)

| What | How | Effect |
|---|---|---|
| dev back to the code before the merge, at once | go-steps `auto-dev off`, then `deploy dev <40-char sha of main before the merge>` | dev runs the old code; `auto-dev on` later deploys the newest `main` again |
| the change gone from `main` | a PR that reverts the squash commit; auto-dev then deploys it to dev | as before the merge |
| the data | nothing to do: the `energy_*` tables are new, and code without this change never reads them | none |
| app.earthgrep.com | not touched by any of this; it changes only with a release (Linus) | none |

## How it is wired

| Part | Where |
|---|---|
| Tables `energy_assets`, `energy_osm_extra`, `energy_query`, `energy_turbines`, `energy_state_totals`; functions `energy_solar_mw`, `energy_wind_kw`, `energy_near` | `infra/aws/osm/energy.sql`, loaded by `energy.sh` (build phase `energy`, `energy-apply.sh`) |
| One batched lookup per show, solar estimate, fake | `src/tools/earthgrep_tools/energy.py` (settings: `EARTHGREP_OSM_DSN`, `energy_pg_timeout_s` 5 s) |
| Filter rules, kinds -> categories, change-round years | `src/agents/earthgrep_agents/v2/energy.py` |
| `ShowIn.energy`, `ShowOut.energy`; doc for the model | `v2/schemas.py`, `v2/tools/show.py`, `v2/docs/show.md` |
| `ResultItem.energy` (`EnergyFacts`), API contract 1.7.0 | `src/common/earthgrep/agent_schemas.py`, `docs/ms2/api/openapi.yaml` |
| Stored selection (API, exports, make_file, replay show the same places) | `earthgrep.showing.energy_of_show`, `earthgrep.results_export`, `earthgrep_api.chats.shown`, `v2/replay.py` |
| Place panel and export | `src/frontend/src/app2/PlaceDetail.tsx`, `results.ts`, `exportRound.ts` |
| Tests | `src/tools/tests/test_energy.py` (PostGIS part with `EARTHGREP_TEST_OSM_DSN`), `src/agents/tests/test_v2_energy.py`, `src/api/tests/test_chats_api.py`, frontend `results.test.ts`, `exportRound.test.ts` |

Speed and cost: nothing runs unless the agent passes `energy`. With it, one query of ~40 ms for 500 results (local,
whole US). The tool definitions grow by ~1.7 k characters (~420 tokens), cached with the system prompt; no extra model
call and no extra photo check.

## Tables after `infra/aws/osm/energy.sh` (in the OSM database, next to `osm_polygons`, `regions`, `padus`)

- **`energy_assets`**: one row per EIA plant and category. Key columns: `asset_id` (`eia:<plant>:<category>[:planned]`),
  `category`, `status` (operating/planned/retired), `retired_year`, `capacity_mw` (AC nameplate), `capacity_mw_dc`, `storage_mwh`,
  `duration_h`, `first_year`, `latest_year`, `name`, `state`, `county`, `geom_point`, `geom_footprint`,
  `footprint_source`, `area_m2`, `acres`, `length_ft`, `width_ft`, `osm_ref`, `turbines`, `rotor_m`, `hub_m`, `mounting`.
- **`energy_osm_extra`**: OSM power plants that match no EIA asset (mostly under 1 MW). MW from the OSM tag, or for
  ground-mounted solar estimated from the outline (`capacity_is_estimate`, `capacity_low_mw` / `capacity_high_mw` = 80 % range).
- **`energy_query`** (a table with gist indexes): both of the above with one column set. **This is what `show` reads.**
- **`energy_turbines`**, **`energy_state_totals`**.
- Functions: `energy_solar_mw(area_m2, state, mounting, build_year, outline)` (outline = 'registry' | 'osm' | 'detected'), `energy_wind_kw(rotor_m, hub_m)`,
  `energy_near(geom, radius_m)`.

Footprint priority: USPVDB outline, then OSM outline tagged `ref:US:EIA` = plant id, then an OSM outline of the same
source within 300 m, then (solar, wind, battery) within 2 km when the outline's size fits the registry MW, then the
turbine hull for wind. Each OSM outline goes to at most one asset.

## Categories (`category`; the agent names coarse kinds that map to them)

| User says | `kinds` (show) -> categories (tables) |
|---|---|
| solar farm, solar plant, PV | solar -> `solar_pv`, `solar_thermal` |
| wind farm, wind turbines | wind -> `wind_onshore`, `wind_offshore` |
| battery, battery storage, BESS | battery -> `battery`, `storage_other` |
| hydro, dam with a power plant, pumped storage | hydro -> `hydro`, `pumped_storage` |
| nuclear plant | nuclear -> `nuclear` |
| coal plant | coal -> `coal` |
| gas plant, natural gas | gas -> `gas_combined_cycle`, `gas_turbine`, `gas_engine`, `gas_steam`, `gas_other` |
| oil / diesel plant | oil -> `petroleum` |
| geothermal | geothermal -> `geothermal` |
| biomass, waste-to-energy, landfill gas | bio -> `biomass`, `waste_to_energy`, `landfill_gas` |
| "power plants" (any) | all kinds |

Year: "built after y" means `first_year > y` (the year the first generator of that technology came online, EIA).
"Expanded after y" means `latest_year > y`. Planned projects carry their planned year and `status = 'planned'`; retired ones `status = 'retired'` and `retired_year`.

## Accuracy (state it next to every estimate)

| Case | Median error | Source of the number |
|---|---|---|
| Registry MW (EIA-860M) | exact (operator-reported nameplate) | EIA |
| Solar from a hand-drawn outline (USPVDB-like) | 19.3 % (17.0 % with state offsets) | 6,609 USPVDB sites, 5-fold CV |
| Solar from an OSM outline (offset x0.83, `outline => 'osm'`) | 20.0 % | 3,727 EIA solar plants with an OSM outline, split-half |
| Solar from a machine-detected footprint | 20.6 % after refit | 3,916 TransitionZero sites (refit on Earthgrep's own detections before quoting) |
| Wind turbine kW from rotor and hub height | 9.6 % | 72,536 USWTDB turbines, 5-fold CV |
| Wind project MW (sum of turbine estimates) | 10.7 % | 1,825 USWTDB projects |
| OSM `plant:output:electricity` vs EIA | equal in the median; 69 % within 10 % | 4,344 plants with both |

## What is not covered

- Rooftop solar and home batteries: state totals only (privacy and data: no per-site public data).
- Plants under 1 MW that are neither in OSM nor detectable at 40 m.
- Build year of OSM-only plants comes from `start_date` where tagged; otherwise empty. AlphaEarth's yearly layers
  (2017-2025) could supply "first year visible" for detections; this is not done here.
- Offshore wind: in the table, but AlphaEarth covers land, so not searchable by embedding.

## Attribution

U.S. Energy Information Administration, EIA-860M (October 2026) and EIA-861M (September 2026), public domain.
U.S. Large-Scale Solar Photovoltaic Database v4.0 and U.S. Wind Turbine Database V9.1, USGS and LBNL, public domain.
Outlines: (c) OpenStreetMap contributors, ODbL.

## Files

| File | What |
|---|---|
| `infra/aws/osm/energy_fetch.sh` | Downloads the public source files (EIA, USGS; no login) into a data folder |
| `infra/aws/osm/energy_build.py` | Builds `energy_us.gpkg` (35 MB, not in git) from the public source files: EIA-860M Oct 2026, USPVDB v4.0, USWTDB V9.1, EIA-861M Sep 2026 |
| `infra/aws/osm/energy.sh`, `energy.sql`, `energy-apply.sh` | Loader, same pattern as `padus.sh` / `padus.sql` / `scopes-apply.sh` |
| `infra/aws/osm/energy_queries.sql` | Query templates Q1-Q4 for the agent tool |
| `infra/aws/osm/energy_validate.sql` | Coverage report and example queries, run after a load |
| `infra/aws/osm/energy_params.json` | Estimation coefficients and their tested errors |
| `infra/aws/osm/energy_fixture.py` | Cuts one state out of `energy_us.gpkg` (test fixture) |
| `energy_us_RI.gpkg` (418 KB, made by `energy_fixture.py`) | Rhode Island subset for `@pytest.mark.postgis` tests next to the RI OSM extract (`src/tools/tests/postgis_ri.sh`). `*.gpkg` is git-ignored: generate it in the test setup or add it with `git add -f` |

## Validation (local PostGIS, full US, 11 Dec 2026)

### Coverage

| | count | MW |
|---|---|---|
| Operating assets (EIA-860M Oct 2026) | 16,063 | 1,421,583 |
| Planned | 1,773 | 287,984 |
| Retired (kept so retired sites are not mistaken for unregistered ones; also queryable) | 3,001 | 299,050 |
| OSM power plants matching no EIA asset | 4,181 (3,796 solar; 2,737 with estimated MW) | 6,208 |

Footprint of operating assets: **89.4 % of MW** (OSM outline by EIA id 67.8 %, turbine hull 11.1 %, USPVDB 9.2 %,
OSM within 300 m 1.1 %, OSM within 2 km size-checked 0.2 %; none 10.6 %). By category (share of MW with a footprint):
coal 97.3, gas steam 96.6, wind 94.5, hydro 94.5, geothermal 93.9, pumped storage 92.3, waste 92.1, solar 90.7,
nuclear 87.8, gas combined cycle 87.1, gas turbine 82.8, battery 81.9, petroleum 73.5, biomass 70.5, gas engine 67.1,
offshore wind 10.2 (AlphaEarth does not cover sea).

### Checks

- OSM `plant:output:electricity` against EIA MW, 4,344 plants with both: median ratio 1.000, 69 % within 10 %.
- Solar estimate on OSM outlines of 3,727 EIA solar plants: without correction median error 28.0 % (OSM outlines
  are looser than USPVDB's); with the fitted outline offset (x0.83, `outline => 'osm'`) **20.0 %** (split-half), 50 %
  within 20 %.
- Multi-part farms: OSM blocks within 2 km of a larger registry plant of the same source are treated as parts of it
  (removed about 600 duplicate solar blocks from the OSM-only list).

### Example queries (template Q1 in `energy_queries.sql`, through psycopg)

| Query | Result |
|---|---|
| Solar farms over 50 MW built after 2020 (US) | 740 plants, 110.7 GW, none estimated. Top: Gemini Solar Hybrid NV 690 MW (2024), Hecate Longhorn TX 650 (2026), Hornet TX 600 (2025), Double Back Diamond IL 593 (2024), Fox Squirrel OH 577 (2023) |
| Solar under 5 MW in Massachusetts (any year, with estimates) | 561 sites, 63 of them estimated from OSM outlines; 556 when the whole 80 % range must be under 5 MW |
| Battery storage over 100 MW built after 2022, Texas | SAHARA BESS 409 MW / 817 MWh (2026), Platinum 348 / 298, SMT Ironman 304 / 441, Rodeo Ranch 300 / 600 ... |
| Battery storage over 100 MW built after 2022, California | Menifee Power Bank 680 MW / 2,720 MWh (2024), Bellefield 500 / 2,000 (2025), Kola 400 / 1,800 (2025) |
| Wind farms under 20 MW built before 2005 | 64 plants, 287 MW |
| Gas plants (combined cycle) over 1,000 MW built after 2015 | Orange County Advanced TX 1,306 MW (2026), Intermountain UT, Seminole FL, Guernsey OH 2,055 MW, CPV Three Rivers IL |
| Planned solar over 500 MW | 19 projects, 15.4 GW |
| Enrich (Q2): a 600 m box inside Gemini Solar | Gemini Solar Hybrid, solar 690 MW + battery 380 MW, EIA-860M |
| Estimate (Q3): 40 ha detected solar footprint, MA, 2022 | 15.8 MW (80 % range 10.7-23.1) |
| State totals (Q4): Massachusetts | rooftop solar 3,285 MW (1,625 residential); batteries paired with solar 168 MW in 2,938 homes |

Q1 takes **24-53 ms** for the whole US (sequential scan of 21 k rows; no tuning needed).

### Known gaps

- OSM-only plants rarely carry `start_date`, so "built after y" excludes most of them. Registry plants always have a year.
- `gas_other`, `landfill_gas` and offshore wind have few footprints; their MW and year still work.
