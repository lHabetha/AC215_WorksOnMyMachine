# Build plan for the parallel buildout (copy of the "Build plan" tab, 29 Oct)

Eight contract PRs merge first; after them ~40 small PRs run in parallel, each <500 lines with tests and fakes. `main` stays deployable: the new agent runs only where `AGENT_HARNESS=v2` is set (dev stack), the new UI lives at `/app2` until a cutover PR, search service changes are additive.
The Final proposal tab (01-final-proposal.md) wins where this differs: polygon scopes (P20, P21, P23, P24, P31) and LR (P35 and the refine half of P36) ARE in the first version; 11 agents with checkpoints; prompts used as DRAFT without review; per-message stop is $2 / 20 min.

## Choices the contracts freeze
- Check labels: `sure_yes` +1, `likely_yes` +0.5, `unsure` 0, `likely_no` −0.5, `sure_no` −1; `unchecked` (no score) display only. UI words live in `lib/words.ts` so Linus can rename them without touching the enum.
- Search type: `initial` or `refine` (`historic` reserved). Direction always follows the type: initial = mean of examples, refine = anchored LR. Never swapped; model and final message see it.
- Show filter: `default` (hides only `sure_no`), `all`, `sure` (only sure_yes; plus likely_yes per final proposal "only the highly correct ones" = sure + probable; where images too coarse for sure, unsure stay too).
- Caps: potential results default 100, max 500; at most 250 shown, enforced in `show` and in the UI.
- Checks: every potential result checked (default 100); a place already checked in this search keeps its label; no check result reused across searches; a running check always finishes, even past G7's time limits.
- Year: code sets `years=[2025]`; set_scope schema has NO year field; layers `l40-2025` and `l320-2025`.
- Scan depth: owned by search service: `scan_rule` base = max(0.6 % of cells, n); lr = max(base, min(4 % of cells, LR cap 400M)); n = 6,000,000 until E1.
- LR labels: per final proposal table (see 01). Class = sign of score, weight = size, unsure left out; refine allowed after every check; with <5 checked negatives it leans on background cells and warns.
- No label sharing: `labels.search_id NOT NULL`; the store's only label read is `labels_for_search(search_id)`; a test and an eval check it.
- Scope outlines in the app DB: GeoJSON in jsonb, not PostGIS (laptop/CI Postgres has no PostGIS).
- Chat history: each user message is a fresh model conversation: earlier turns as text plus the search index; tool history only through find_feedback.
- Search handle: model sees "s1","s2"; DB and API use uuids; `set_scope(search_id="new")` opens a search and is the only Earthgrep tool allowed while the chat has none (web search, web fetch and a plain reply stay allowed).

## Contracts first (agent 0)
| ID | Contract | Files | Needs |
| P01 | Shared enums, records, constants (100, 500, 250, 2025, 20 min per message, $2), event payloads | src/common/earthgrep/agent_schemas.py | none |
| P02 | Tool input/output models with `status`, `next`, `budget`; DRAFT tool doc stubs | src/agents/earthgrep_agents/v2/schemas.py, v2/docs/*.md | P01 |
| P03 | Migrations 0004 chats, 0005 agent_steps, 0006 llm_calls, 0007 scopes; a CI job on postgres:16 | src/common/earthgrep/migrations/ | P01 |
| P04 | ChatStore interface + in-memory store, with the test that no label crosses searches | src/common/earthgrep/chats.py | P01, P03 |
| P05 | openapi 1.3.0: chats list, rename, delete, detail; job cancel; new events; tiers; up to 500 results; route stubs | docs/ms2/api/openapi.yaml, schema.d.ts | P01 |
| P06 | Frontend mock fixtures: a full v2 stream, can't answer, a question, a refined round, 500 places | src/frontend/src/mocks/ | P05 |
| P07 | Search API additions as models only: scan_rule, return_cells, scope_id, k_sites up to 500, /v1/sample, /v1/scopes, per-cell vectors, LR endpoint models; a fake search | src/search/earthgrep_search/app.py, backends.py | P01 |
| P08 | Agent interfaces and fakes: tool context, tool result, gate, checker, meter; settings flags | src/agents/earthgrep_agents/v2/api.py, fakes.py | P01, P02, P04, P07 |

## Work packages ("Needs" are the only order)
| P09 | agents | Move MS2 helpers (chips, geometry, seed matching) out of harness.py, no behaviour change | none |
| P10 | docs | Decisions D22+ in docs/decisions.md, CONTEXT status line, docs/agent/README.md | P01–P08 |
| P11 | common | Postgres ChatStore, passing the same tests as the in-memory store | P03, P04 |
| P12 | api | Chats endpoints: list, rename, soft delete (also cancels running job), detail; POST /jobs writes the chat and both messages; other users' chats return 404 | P04, P05 |
| P13 | api | Real cancel; job history from Postgres after Redis' 24 h; feature flags in /session; sweeper fills cost from ledger | P03, P05, P11 |
| P14 | agents | Meter and ledger: the only Anthropic client, Redis reserve and settle, llm_calls rows, spool; pricing fixes; MS2 harness uses it too | P03, P08 |
| P15 | agents | Job lifecycle and step recorder (agent_steps), each step with user, chat, message, search ids and duration; cancel checked between steps | P03, P04, P08 |
| P16 | search | Scan rules (0.6 % or n; LR rule), 500 places, more top cells kept; old path untouched | P07 |
| P17 | search | Each place returns its best ≤10 cells; per-cell vectors for example outlines | P07 |
| P18 | search | /v1/sample: random background cells from a scope | P07 |
| P19 | search | Bench tools for E1 and E2: scan-rule latency, recall for given vectors, fitting n | P16 |
| P20 | search | Scope masks (/v1/scopes) behind a flag | P07 |
| P21 | search | Masked scan with scope_id; no 60-region limit | P16, P20 |
| P22 | tools | Region alias table and named groups; cell estimates | P01 |
| P23 | infra/geo | Subdivided regions and indexes for military, protected-area and boundary tags in the OSM database (operator applies it); PAD-US load | none |
| P24 | tools | OSM scope resolver: admin areas, theme recipes per country, buffers, union, intersect, minus | P02, P22, P23 |
| P25 | tools | Wikidata counts and OSM relation lookup | none |
| P26 | tools | Chip overlay: place outlined in yellow, effective sharpness | none |
| P27 | agents | The loop (20 min per message, job timeouts to match): system prompt + fixed tools, fresh conversation per message, chat-state message, streamed summarized thinking (display: summarized), gates, budgets, final message kinds | P08, P14, P15 |
| P28 | agents | Routing and chat state (the five rules) | P27, P04 |
| P29 | agents | Gates G1–G7 (G6 only warns), round fingerprint including labels, budgets | P02, P08 |
| P30 | tools | set_scope on whole regions: year 2025, expected and potential results, search_possible, security slot, doc | P02, P04, P08, P22 |
| P31 | tools | set_polygon / set_scope on polygons; "not supported yet" while the flag is off | P30, P24; live: P20, P21 |
| P32 | agents | Haiku checker: five labels, no expected count in prompt, structured output, sureness caps, bias presets as DRAFT prompt files, streamed check events; logs chip ms, Haiku ms, 429s per check; Haiku concurrency is a setting | P01, P08, P09 |
| P33 | tools | check: targets, diagnosis against expected count, refine offered in `next`, doc | P02, P29, P32 |
| P34 | tools | find_examples: osm, wikidata, places; inline check; source guide and free web search in the doc | P02, P08, P29 |
| P35 | common | LR library: training set, background, anchored LR, cross-validation, calibration | P01 |
| P36 | tools | search: initial + refine (LR); rounds and results saved, doc | P02, P07, P08, P29, P35 |
| P37 | tools | show and finalize: caps, filters, scope line, "changed since" line, new-search note, doc | P02, P08, P29 |
| P38 | tools | find_feedback: full record of every round and result (paged, never cut), diagnosis form, try-again rule, doc | P02, P04, P08, P15, P29 |
| P39 | agents | System prompt and doc loader with DRAFT banners and prompt version; review checklist for Linus covering every prompt | P02, P08 |
| P40a | agents | Scripted model for offline tests and `make up` | P08 |
| P40b | e2e | Laptop stack on v2; e2e test checks final kind, tiers, ledger rows and chat rows | P11–P15, P27–P38, P40a |
| P41 | frontend | App shell: four resizable panes, fold to a rail, saved layout, map padding; at /app2 | P06 |
| P42 | frontend | Chats sidebar with rename and delete; account wheel and account page | P05, P06, P41 |
| P43 | frontend | Chat pane: composer, Stop, server-side chats, sends the active search id | P05, P06, P41 |
| P44 | frontend | New event types incl. thinking deltas, folded into process items | P05, P06 |
| P45 | frontend | Process panel: thinking streamed word by word, live items with full tool output one click away, cost line, auto-fold, status words | P43, P44 |
| P46 | frontend | Final message kinds, refined-round note, export and cost footer | P43, P44 |
| P47 | frontend | Results sidebar by tier with scores and filters; map shows only listed places, fades probably-not, outlines the scope | P41, P44 |
| P48 | frontend | Export JSON and CSV with tier, score, round, resolution, year | P05 |
| P49 | frontend | Phone layout and accessibility | P41–P47 |
| P50 | frontend | Cutover on dev: /app becomes the new shell; old column and browser-stored chats go (dev only, later) | P41–P48, P40b |
| P51 | infra | Dev stack flags: AGENT_HARNESS=v2, streamed summarized thinking, full process detail incl. full tool outputs, cost shown, web search max_uses high enough never to bind | P08, P13 |
| P52 | agents | Policy evals offline, plus ~10 live prompts | P40a; live: P40b |
| P53 | agents | Apply E1 and E2 results to settings | E1, E2 |
Experiments: E1 = scan-speed test on the search box (sets n); E2 = LR quality test; E3 = check calibration.

## Rules for the workers
- Branch `v2/<area>/<slug>` (e.g. v2/lr/fit). PR titles start with the area (`contract:`, `search:`, `agents:`, `api:`, `tools:`, `frontend:`, `infra:`, `docs:`). Under 500 lines each, generated files not counted.
- Only P03 adds migrations 0004–0007. A later schema change gets the next number from the orchestrator. Never edit an applied migration. Plain postgres:16: no PostGIS, no pgvector, no CONCURRENTLY.
- Contracts change only through a serialized `contract:` PR merged by the orchestrator.
- Every package has a test, an offline path (fakes, `make up` or sample data), a log line with a `run_id`, clean ruff and ty, coverage ≥ 70 %.
- Search service changes stay additive; deploys go through infra/aws/search/deploy.sh.
- Every tool package writes its own v2/docs/<tool>.md, marked DRAFT.
- Nothing goes to app.earthgrep.com (deploy.sh release) until Linus approves v2.
