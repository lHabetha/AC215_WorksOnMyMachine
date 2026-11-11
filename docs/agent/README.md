# Search agent v2

The v2 agent answers one chat message with one loop over a few tools. The model does what needs language or eyes
(reading the request, picking examples, writing the answer, Haiku's image checks); code does what needs numbers
(scan depth, averaging examples, logistic regression, caps, gates, cost). Decisions and their reasons: D23–D33 in
[`../decisions.md`](../decisions.md). Binding interfaces: [`CONTRACTS.md`](CONTRACTS.md).

**Status (30 Oct 2026):** all four checkpoints are tagged (`v2-cp0` … `v2-cp4` = aa25fce). The agent runs on
dev.earthgrep.com with `AGENT_HARNESS=v2` and the new app at `/app2`; the MS2 harness stays the default elsewhere.
Measured numbers (live prompts, time and cost per message, LR timing, E2, E3): [`cp4-2026-10-30.md`](cp4-2026-10-30.md).
The build spec it was made from (final proposal, build plan, long version, status words): [`spec/`](spec/).

## One message, step by step

Golf courses in Massachusetts, as the scripted model and the laptop end-to-end test run it:

| Step | Who | What happens | Where it is stored |
|---|---|---|---|
| 1 | API | `POST /jobs` writes the chat (new or existing), the user message and an empty agent message, then queues the job | `chats`, `messages` |
| 2 | loop | a fresh model conversation: system prompt, earlier messages as text, one line per search (`s1 … · 40 m · 2025`) | `agent_steps` (model call), `llm_calls` |
| 3 | `set_scope(search_id="new")` | opens search `s1`: region, 40 m or 320 m, expected and potential results (100), `search_possible` | `searches`, `scopes` |
| 3b | `set_polygon` | for anything that is not a whole region (a county, national parks, near the coast): builds the area and stores it as a mask in the search service | `scopes`, search service `/v1/scopes` |
| 4 | `find_examples` | OSM with the best tag (then Wikidata, then the web); Haiku checks each example on an outlined image (a censored patch at a sensitive site counts for it, D38) | `places` (origin example), `labels` |
| 5 | `search(type="initial")` | mean of the accepted examples (≥ 3), scanned at `max(0.6 % of cells, n)` by the search service | `rounds`, `results`, `places` |
| 6 | `check` | Haiku scores every potential result from −1 to +1 on chips up to 4 km (D38); code caps coarse images and diagnoses found vs expected | `labels`, `check_result` events |
| 7 | `search(type="refine")` | optional: anchored LR fitted and scanned on the search box (`/v1/lr`), only new places get checked | `rounds` (65-number direction), `results` |
| 8 | `show` | sends a round's results to the app with a filter (default hides "probably not" and "sure no"; at most 250) | `show` event, `messages` |
| 9 | loop | final message: scope and resolution, what changed, or why it cannot answer; kind = results, reply, question or cant_answer | `messages.kind`, `final` event |

Every tool result ends with `status`, a one-sentence `next` hint and the remaining `budget` (dollars, seconds, refine
rounds). A follow-up on an earlier search first calls `find_feedback` twice: once for the record, once with the
diagnosis form; only then may the search change (G5).

## Where the code lives

| Piece | Files | Package (agent) |
|---|---|---|
| Shared enums, constants, records, event payloads | `src/common/earthgrep/agent_schemas.py` | P01 (0) |
| Tool inputs and outputs; tool docs (DRAFT) | `src/agents/earthgrep_agents/v2/schemas.py`, `v2/docs/<tool>.md` | P02 (0), each tool's owner |
| Tables: chats, messages, searches, places, rounds, results, labels, agent_steps, llm_calls, scopes, chat_files | `src/common/earthgrep/migrations/0004`–`0008` | P03 (0) |
| Chat store: in memory and Postgres, one shared test suite | `src/common/earthgrep/chats.py`, `chats_pg.py` | P04 (0), P11 (1) |
| API: chats, cancel, steps, v2 events | `src/api/earthgrep_api/`, `docs/ms2/api/openapi.yaml` | P05 (0), P12–P13 (1) |
| Search service: scan rule, best cells, background sample, masks, LR | `src/common/earthgrep/search_v2.py`, `src/search/earthgrep_search/` | P07 (0), P16–P21 (3), P35 (4) |
| LR library: training set, background, anchored fit, calibration | `src/common/earthgrep/lr.py` | P35 (4) |
| Interfaces (ToolContext, ToolResult, Gate, Checker, Meter, EventSink) and fakes | `src/agents/earthgrep_agents/v2/api.py`, `fakes.py` | P08 (0) |
| Meter and ledger, step recorder, loop, routing, gates, system prompt, scripted model | `src/agents/earthgrep_agents/v2/` | P14, P15, P27–P29, P39, P40a (2) |
| Tools | `src/agents/earthgrep_agents/v2/tools/` | set_scope, set_polygon (5); find_examples, check (6); search, show, find_feedback (7); refine (4); make_file (PDF/CSV/GeoJSON files, `v2/files.py`) |
| Frontend `/app2` | `src/frontend/src/` | P41–P50 (8) |
| Dev stack and search box deploys | `infra/aws/` | P51 (9) |
| Laptop end-to-end test, evals, experiments E2/E3, these docs | `scripts/`, `src/agents/tests/`, `docs/` | P10, P40b, P52, P53 (10) |

## Rules code enforces

- Gates G1–G7 (D30): nothing before `set_scope`; ≥ 3 examples before an initial search; ≥ 3 positives before a refine;
  no round identical to an earlier one; follow-ups through `find_feedback`; G6 only warns; each message wraps up at
  18 min and stops at 20 min or $2. A refusal is the tool's normal output with `status=refused` and what to do instead.
- Year 2025 only; 100 potential results by default, 500 at most; 250 shown at most; "sure no" hidden by default.
- Labels belong to one search: the store's only label read is `labels_for_search(search_id)`.
- The scan depth belongs to the search service (D26); neither the user nor the agent sets it.
- Every Anthropic call goes through the `Meter` and writes one `llm_calls` row (D31); the ledger is never deleted.

## Running it

```bash
make sync && make test                        # unit tests incl. the in-memory and Postgres store suites
uv run pytest src/agents -k v2                # the v2 agent pieces on fakes
make up                                       # laptop stack (fake agent, password "dev"): map :3000, API :9000
make e2e                                      # one MS2 query end to end on the laptop stack
make up-v2 / make e2e-v2                      # the laptop stack on v2 (scripted model) / the CP2 message and its checks
uv run python -m earthgrep_agents.v2.evals.policy                                 # offline policy evals (P52)
uv run python -u scripts/live_prompts.py https://dev.earthgrep.com --ipv4        # live prompts (CP3 set)
```

`make up-v2` runs v2 with the scripted model (no keys, no network); `make e2e-v2` checks the final kind, the tiers,
the ledger rows and the chat rows, and `scripts/e2e_app2.mjs` checks `/app2` in a browser. Settings that matter
on dev: `AGENT_HARNESS`, `AGENT_THINKING_DISPLAY`, `AGENT_PROCESS_DETAIL`, `AGENT_SHOW_COST`, `AGENT_MESSAGE_BUDGET_USD`,
`AGENT_HAIKU_CONCURRENCY`, `AGENT_LR`, `AGENT_POLYGONS` (all in `src/agents/earthgrep_agents/settings.py`).

## Changing prompts and tool docs

The system prompt and every tool doc are files marked `DRAFT`: they are used as they are and may still change a lot.
A tool doc (`v2/docs/<tool>.md`) is the tool's description for the model; its input schema comes from the tool's
`*In` model. Edit the file, bump the prompt version, and run the policy evals (offline with the scripted model,
P52) before deploying to dev.

## Evals and experiments

- **Rules** (P52, `v2/evals/rules.py`): checked on every live run: no label crosses searches; "sure no" hidden by
  default; ≤ 250 shown and ≤ 500 potential; the year; no tool call after `search_possible=false`; "try again" changes
  something; the final message names scope and resolution. Follow-ups: which search was picked and the diagnosis.
  Can't answer: a clear answer and no search spend. Cost and time per message from the ledger. Offline on the scripted
  model: `python -m earthgrep_agents.v2.evals.policy` (plumbing only; the prompts are never read).
- **Quality benchmark** (D37, 8 Nov 2026): `scripts/bench.py run <lab> --prompts bench_queries [--core] --repeat 3`
  scores each of the 20 new-search queries of `scripts/bench_queries.py` for precision of the shown places and recall
  against the held-out OSM truth frozen in `scripts/truth/` (`v2/evals/quality.py`; truth built on the lab VM with
  `bench.py truth`, `v2/evals/truth_osm.py`). Runs are kept in `bench-runs/`, compared with `bench.py compare`, and
  tracked live in Weights & Biases with `--wandb` (a point per finished prompt; `scripts/bench_wandb.py` re-uploads a finished run). Runbook: `infra/aws/lab/README.md` §4b.
  Summary of the findings and of every change kept: [`findings.md`](findings.md). Anthony's six year and change
  queries over New England are a second set, `--prompts bench_anthony` (no truth: judged on years, direction, regions).
- **Live prompts** (CP3): a new search, a follow-up, try again, LR refine, a polygon, can't answer, another year.
- **E1** scan speed on the search box (sets `n` and the LR cap), **E2** LR quality (golf MA, solar TX, runways CO),
  **E3** check calibration (sets the sureness caps). P53 applies E1 and E2 to settings.
