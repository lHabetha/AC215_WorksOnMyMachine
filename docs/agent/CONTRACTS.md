# Search agent v2: contracts P01–P08

The binding interfaces of the v2 build (CP0). Change them only through a `contract:` PR merged by the
orchestrator; ask in your checkpoint report. Spec: final proposal > build plan > long version.

## Where each contract lives

| P | Contract | Files |
|---|---|---|
| P01 | Enums, constants, records, app event payloads | `src/common/earthgrep/agent_schemas.py` |
| P02 | Tool inputs/outputs (`status`, `next`, `budget`), DRAFT tool docs | `src/agents/earthgrep_agents/v2/schemas.py`, `v2/docs/*.md` |
| P03 | Migrations 0004 chats, 0005 agent_steps, 0006 llm_calls, 0007 scopes, 0008 chat_files | `src/common/earthgrep/migrations/` |
| P04 | `ChatStore` protocol, in-memory store, shared store test suite | `src/common/earthgrep/chats.py` |
| P05 | API 1.3.0: chats, cancel, steps, v2 events; route stubs (501) | `docs/ms2/api/openapi.yaml`, `src/api/earthgrep_api/`, `src/frontend/src/api/schema.d.ts` |
| P06 | Frontend v2 fixtures | `src/frontend/src/mocks/` |
| P07 | Search service v2 models, 501 routes, FakeSearch | `src/common/earthgrep/search_v2.py`, `src/search/earthgrep_search/app.py` |
| P08 | ToolContext, ToolResult, Gate, Checker, Meter, EventSink, settings flags, fakes | `src/agents/earthgrep_agents/v2/api.py`, `v2/fakes.py`, `settings.py` |

## Frozen choices (02-build-plan)

- **Check labels** `CheckLabel`: `sure_yes` +1, `likely_yes` +0.5, `unsure` 0, `likely_no` −0.5, `sure_no` −1
  (`CHECK_SCORES`). Display tier `Tier` adds `unchecked` (no score). UI words live in the frontend's `lib/words.ts`.
  `LabelSource`: `haiku` (a check), `agent` (the agent's own label after it looked at the image, tool `look`), `user`
  (old marks); the label that counts is user over agent over Haiku, then the newest (`chats.latest_labels`).
- **Search type** `SearchType`: `initial` (mean of accepted examples) or `refine` (anchored LR); `historic` reserved.
  The direction always follows the type. `Round.direction` has 64 numbers (initial) or 65 (refine: 64 effective
  weights `w + γ·m`, then the bias `b`).
- **Show filter** `ShowFilter`: `default` hides only `sure_no`; `all`; `sure` = sure_yes + likely_yes (unsure too
  where images are too coarse for sure, with a note). `SHOW_TIERS` maps filter to tiers.
- **Caps**: `DEFAULT_POTENTIAL` 100, `MAX_POTENTIAL` 500 (only the user raises it), `MAX_SHOWN` 250.
- **Checks**: every potential result is checked; a place already checked in this search keeps its label; no check
  result is reused across searches; a running check always finishes, even past G7.
- **Year**: always `YEAR` = 2025; `set_scope` has no year field; layers `layer_name(40)` = `l40-2025`, `l320-2025`.
- **Per message (G7)**: wrap up at `WRAP_UP_S` (18 min), stop at `MESSAGE_WALL_S` (20 min) or
  `MESSAGE_BUDGET_USD` ($2). At most `MAX_REFINE_ROUNDS_PER_MESSAGE` = 3 refine rounds.
- **Scan depth** is owned by the search service: initial `max(0.6 % of cells, n)`, refine
  `max(base, min(4 % of cells, 200 M))` (LR call deadline 40 s on the box, agent timeout 50 s: `LR_DEADLINE_S`, `LR_CLIENT_TIMEOUT_S`), `n` = 6,000,000 until E1 (`SCAN_*`, `LR_SCAN_*`).
- **LR labels**: class = sign of the score, weight = its size, unsure left out; examples up to 20 cells, results best
  ≤ 10 cells, 20,000 background cells (none within 500 m of a yes). Fewer than 5 checked negatives: still runs, warns.
- **No label sharing**: `labels.search_id NOT NULL`; the store's only label read is `labels_for_search(search_id)`.
  Reusing an earlier search's results (1.3.9) copies its labels into the new search as new rows; no row is shared.
- **Scope outlines**: GeoJSON in `jsonb`, no PostGIS (plain postgres:16 in laptop/CI).
- **Chat history**: each user message is a fresh model conversation (earlier turns as text + the search index lines,
  `search_line()`); tool history only through `find_feedback`.
- **Search handle**: the model sees `s1`, `s2` (`search_handle(n)`); DB and API use uuids.
  `set_scope(search_id="new")` opens a search and is the only Earthgrep tool allowed while the chat has none.
- **Ids**: chats, messages, searches, scopes, rounds, places, labels, steps are `uuid`; `user_id`, `job_id` stay text.
- **Events**: the job event envelope `{seq, type, at, data}` stays (polling `GET /jobs/{id}?after=`); v2 adds the
  `EventType` values with payloads in `EVENT_DATA`. Clients ignore unknown types and fields.

## Gates (`Gate`)

G1 nothing but set_scope before a scope, nothing after `search_possible=false` · G2 initial needs ≥ 3 accepted
examples · G3 refine needs ≥ 3 positives (thin negatives warn) · G4 no round identical to an earlier one (fingerprint)
· G5 follow-ups go through find_feedback first (`look` and `make_file` excepted: they change no search) · G6 warning
only (3 example rounds or 45 s before the first search) · G7 per-message time and money (show and make_file still run
while wrapping up).

## Storage (P03, P04)

- Tables: `chats`, `messages`, `searches`, `places` (examples and result places of one search), `rounds`, `results`
  (round × place, rank ≤ 500), `labels` (0004); `agent_steps` (0005, no FKs); `llm_calls` (0006, no FKs, a trigger
  refuses DELETE, `anthropic_id` unique); `scopes` (0007, GeoJSON jsonb); `labels.source` may be `agent` (0008);
  `chat_files` (0009: make_file's files, metadata + `bytea` content ≤ 5 MB, cascade with the chat). Next migration
  number: ask main (0010+).
- Tests on a real postgres:16: `earthgrep.testing.postgres_server()` uses `$EARTHGREP_TEST_PG_DSN` or starts a
  throwaway docker container (skips without docker); fixtures `pg_server` / `pg_dsn` (fresh database) in
  `src/common/tests/conftest.py`. CI's `test` job has a postgres:16 service.
- `ChatStore` (earthgrep.chats): chat reads take the user id (others' or deleted chats read as None);
  `open_search` assigns the next handle and activates it; the only label read is `labels_for_search`; `add_labels`
  refuses a label for another search's place; `latest_labels()` picks the label that counts (user beats the agent's
  own look, which beats Haiku; then newest). The suite in `src/common/tests/test_chats.py` runs for every entry of `conftest.STORE_FACTORIES`: P11 adds
  `"postgres"` there.
- Files: `add_file(ChatFile, bytes)` (size must match), `get_file(file_id, user_id)` (the chat's owner only; another
  user's or a deleted chat's file is None), `files_for_message(message_id)`.

## Search service v2 (P07)

- Models in `earthgrep.search_v2` (shared by agents and the search service). All additive: an MS2 body still means
  the MS2 scan. `/v1/search` gains `scan_rule` (`base` | `lr`), `scope_id`, `return_cells` (best ≤ 10 cells per
  place), `cell_vectors`, `k_sites` ≤ 500; `/v1/vectors` gains `return_cells` (≤ 20 cells per outline); new
  `POST /v1/sample`, `POST /v1/scopes`, `GET /v1/scopes/{id}`, `POST /v1/lr` (fit + scan in one call; returns
  places, the 65-number direction, fit stats, timings). They answer 501 until P16–P21 / P35 build them.
- `scan_cells(rule, scope_cells)` is the scan rule; the service owns `n` (default `SCAN_N_CELLS`, set by E1).
- `SearchV2` is the client protocol the agent codes against; the HTTP client and `FakeSearch` come with P08.
- LR takes cell ids with class and weight per place (`LabelledPlace`); vectors never leave the search box.

## Agent tools and interfaces (P02, P08)

- `earthgrep_agents.v2.schemas`: `TOOLS` maps the 8 tool names to `(XxxIn, XxxOut)`. The `*In` JSON schema is the
  tool's input_schema, `v2/docs/<tool>.md` (DRAFT stub, filled by the owner) its description. Every `*Out` extends
  `ToolOut`: `status` (`ToolStatus`), `next` (one sentence), `budget` (`Budget`), plus `gate` and `warnings`. A gate
  refusal is the tool's `*Out` with `status=refused`, `gate` set and only the required fields filled.
  `web_search` / `web_fetch` are Anthropic server tools (`SERVER_TOOLS`), no models. The tool list (and its order,
  `TOOL_ORDER`) is the same for every call of a deployment, so it stays in the cached prompt prefix; adding a tool
  changes that prefix once, at the deploy.
- `look` (`LookIn` / `LookOut`): the agent sees up to 4 places' images itself, as image blocks after the output JSON
  in the tool_result (`ToolResult.blocks`), from `PlaceImages` (the checker's chip pipeline: sharpest source first),
  at most `AGENT_LOOK_MAX_IMAGES` (20, within `AGENT_MAX_IMAGES`) per message. `relabel` writes `Label(source=agent)`
  for places it looked at in this message (`ToolContext.seen`), streams `check_result` and the round again. Not gated
  by G5.
- The model sees handles: searches `s1`; places `e7` (example 7) and `r2.15` (rank 15 of round 2). `set_scope` takes
  `search_id="new"` to open a search. It has no year field.
- `earthgrep_agents.v2.api`: `ToolContext` (ids, store, search, checker, meter, events, settings, cancel flag,
  `budget()`, `call(purpose)`, `resolve("s1")`, `images`, `seen`, `look_images`), `ToolResult` (output, one-line
  summary, full output for agent_steps, `reply_now`, `search_id`, `blocks`), `Tool`, `GateCheck` → `GateVerdict`
  (refuse or warn), `Checker` with `CheckRequest` / `CheckVerdict` and a per-verdict callback, `PlaceImages`
  (`chip(item, size_m, px)`, implemented by both checkers), `Meter` (reserve / settle / create / stream /
  message_usd; the only Anthropic client, books `LlmCall` rows with a `CallContext`), `EventSink`.
- `earthgrep_agents.v2.search_client.HttpSearchV2`: the real `SearchV2` client (fills `layer` = `l40-2025`).
- `earthgrep_agents.v2.fakes`: `FakeSearch`, `FakeChecker`, `FakeMeter`, `ListSink`, `make_context()`.
- Settings (`AgentSettings`): `AGENT_HARNESS` (ms2 | v2), `AGENT_THINKING_DISPLAY` (summarized), `AGENT_PROCESS_DETAIL`
  (full), `AGENT_SHOW_COST`, `AGENT_MESSAGE_WALL_S` / `AGENT_WRAP_UP_S` / `AGENT_MESSAGE_BUDGET_USD` (1200 / 1080 / 2),
  `AGENT_WEB_SEARCH_MAX_USES` (50), `AGENT_HAIKU_CONCURRENCY` (16), `AGENT_LR`, `AGENT_LR_TIMEOUT_S` (50: the box answers `/v1/lr` within 40 s),
  `AGENT_POLYGONS` (off until the masks ship), `AGENT_LOOK_MAX_IMAGES` (20).

## API 1.3.0 and frontend fixtures (P05, P06)

- New endpoints (stubs answer 501 `not_implemented` until P12 / P13): `GET /chats?limit&before` → `ChatList`;
  `GET /chats/{chat_id}` → `ChatDetail` (messages; per search: search, scope, latest round, its results, places,
  labels of that search only, last show); `PATCH /chats/{chat_id}` `{title}` → `ChatSummary`;
  `DELETE /chats/{chat_id}` → 204 (soft, cancels a running job); `POST /jobs/{job_id}/cancel` → 202 `JobCancelled`
  (uses `earthgrep.jobs.request_cancel`); `GET /steps/{step_id}` → `StepDetail` (full tool input/output).
- `JobStatus` adds `cancelled`; `Job.cost_usd`; `JobCreate.options.k` ≤ 500 and `options.search_id` (the search the user
  clicked); `Verification.tier` / `score`; `Event.data` lists the v2 payloads. The v2 schemas in openapi.yaml are
  generated from `earthgrep.agent_schemas` (FastAPI's spec, normalized): change the Python models first, then the
  YAML, then `npm run gen:api`. Avoid `gt=`/`lt=` bounds in API-visible models (oasdiff reads OAS 3.0 bounds).
- Fixtures: `src/frontend/src/mocks/fixtures/v2/{golf-ma,cant-answer,question,refined,places-500}.json`, finished jobs
  with v2 events, made by `uv run python scripts/gen_v2_fixtures.py` (validated against agent_schemas) and checked
  against openapi.yaml by `src/mocks/fixtures-v2.test.ts`. Wiring them into the mock backend is the frontend's (P41+).
- 1.3.2, user marks: `PUT /searches/{search_id}/places/{place_id}/mark` `{mark: yes|no|clear}` → `PlaceMark` (Haiku's
  tier and score, the user's mark, the tier that counts). yes/no write a `Label(source=user, sure_yes/sure_no)`; clear
  removes the user's marks on that place (`ChatStore.clear_user_marks`), so Haiku's label counts again. Other users'
  searches: 404. `SearchDetail.marks` lists the marked places after a reload. Refine (user marks count double) and
  find_feedback read them through `labels_for_search` + `latest_labels` as before.
- 1.3.5, marks removed (Linus): the endpoint, `PlaceMark`, `SearchDetail.marks` and `ChatStore.clear_user_marks` are
  gone, and nothing writes `Label(source=user)` any more. Rows already in the DB stay; refine and find_feedback still
  read them as above.
- 1.3.6, agent labels: `LabelSource` gains `agent` (the v2 agent's own label after it looked at the place's image,
  tool `look`). It counts over Haiku's label; the app shows it like any label (its reason starts "Agent looked").
- 1.3.7, files (make_file): the agent's 9th tool writes a PDF report (summary, counts by tier, places with coordinates
  and map links), CSV or GeoJSON of a round, filtered like show (`MakeFileIn`/`MakeFileOut`, builders in
  `v2/files.py`). Each file is a `ChatFile` row (0009) and a `file` event (`FileData`: file_id, format, name, size,
  places, url); the app shows it as a download card under the answer. `GET /chats/{chat_id}/files/{file_id}` serves it
  as an attachment (nosniff, CSP sandbox, no-store) to the chat's owner only; a job rebuilt from history (after Redis
  forgot it) carries its `file` events. The eval rules fail a final message that names or claims a file no `file`
  event backs. Fixture `report.json` + `fixtures/v2/files/` (the real builders' output) feed the mock route.
- 1.3.9, earlier results as examples (Linus, 4 Nov): `ExampleSource` gains `results` (migration 0010).
  `find_examples(source="results", from_search?, recheck?)` takes the checked yes results (sure or likely yes, the
  label that counts) of a search in the same chat, default the search itself, as accepted examples: sure first, newest
  round first, spread over areas, `limit` per call. Each gets `ref` "result/<place id>", the result's outline and best
  cells, and a copy of its label in this search (`round_id` None, reason "checked in s1 (r1.5): ..."), streamed as a
  `check_result`; no image is checked again. `recheck` checks them with Haiku against this search's concept card
  instead. The direction (initial mean, LR examples) uses a result example's best cells, not its bounding box, and LR
  counts a result that is also an example once (`search.example_items`, `search.copied_from`).
- 1.3.10, energy capacity (Nic, 13 Dec): `ShowIn.energy` (`EnergyFilter`: kinds solar|wind|battery|hydro|nuclear|coal|gas|oil|geothermal|bio, min_mw, max_mw, built_after,
  built_before, include_estimates; default None = show unchanged). With it, `show` looks up every result of the round
  in the OSM database's `energy_query` table (one query, `earthgrep_tools.energy`, US only), attaches
  `ResultItem.energy` (`EnergyFacts`: category, capacity_mw, low/high for estimates, storage_mwh, first_year,
  built_from/built_to from a gained change round, estimate, source, name, asset_id), shows only the results that fit,
  sends the round again with the facts, and returns `ShowOut.energy` (registry / estimated / unknown / kept / hidden).
  Unreachable data is a warning, never an error. A replay re-applies the step's energy filter. Data, loader and
  accuracy: `docs/ms5/energy-capacity.md`.
