# agents

**Milestone:** MS2 (live)

The search agent: an arq worker on the Redis queue `earthgrep:jobs` that answers one query job at a time per slot
(4 per worker). Own loop on the Anthropic Messages API: Claude Sonnet 5.5 plans, finds seed places
(`earthgrep_tools`: OSM, geocoding, Wikidata; web search/fetch), has them checked on NAIP imagery by Claude Haiku 5.5,
builds the query vector and searches the index on eg-core (`/v1/vectors`, `/v1/search`), checks the results and
returns ranked sites. LLMs never touch the vector layers. Full description, budgets, costs and limits:
`docs/ms2/agent.md`.

## Run

```bash
uv run python -m earthgrep_agents            # the worker (needs REDIS_URL; ANTHROPIC_API_KEY, or EARTHGREP_FAKES=1)
uv run python -m earthgrep_agents --check    # healthcheck
make e2e                                     # whole stack on a laptop with the fake agent
```

## Code

`harness.py` (the loop, tools, budgets, events), `prompts.py` (system prompt, tool definitions), `backends.py`
(Anthropic client with the shared `claude:inflight` gate, search client, `earthgrep_tools` adapter), `trace.py`
(per-job traces to `gs://…/traces/`), `worker.py` (arq), `fakes.py` (scripted LLM, fake tools and search for tests
and `make up`), `pricing.py`.
