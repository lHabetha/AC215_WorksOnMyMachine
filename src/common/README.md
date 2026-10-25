# common: the `earthgrep` library

**Milestone:** MS2 (live: imported by every component)

Shared code every component imports. No container of its own.

## Inputs and outputs

| module | contents |
|---|---|
| `jobs` | **MS2:** the job store in Redis shared by `api` and `agents`: `create_job`, `append_event` (atomic Lua append, numbered `seq`), `get_job`, chips, `stale_running_jobs` for the sweeper; queue name `earthgrep:jobs` |
| `db` | **MS2:** Postgres helpers: `migrate` (runs `migrations/*.sql`), `insert_query_run`, `insert_agent_trace` |
| `migrations/` | **MS2:** `0001_query_runs.sql`, `0002_agent_traces.sql` |
| `regions` | US state ids and names (`US-MA`, …) used by the index, search, tools and API |
| `layers` | per-level layer metadata (`TileMeta`) |
| `testing` | test helpers |
| `aef` | tile index, s3 to HTTPS mapping, `read_level` (any 10·2^k m level from the COG overviews), `read_window`, de-/quantisation. Specs cited from the dataset README. |
| `levels` | level sizes (`l10` … `l320`), overview index, `SearchTiers` (coarse / ANN / fine) |
| `grid` | cell identity and 64-bit packing (provisional, D6) |
| `objects` | connected components and greedy object growing (rules from tests 5 and 6, in metres) |
| `runlog` | JSON log lines with `run_id` |
| `config` | `Settings.from_env()` (EARTHGREP_* variables, `.env.example`) |
| `schemas` | pydantic request/response models shared by api, search, index, mcp |
| `links` | Google Maps / Earth links and Esri chip URLs for checking results by eye |

## Run

```bash
uv run pytest src/common
```

## Status

Ported from `experiments/` with unit tests on synthetic arrays (no network).

## Open

Cell-id packing and tile-origin alignment (D6). See `docs/decisions.md`.
