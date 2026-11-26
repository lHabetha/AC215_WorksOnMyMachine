# api

**Milestone:** MS2, extended for MS3 (live on dev.earthgrep.com; example calls in `docs/ms3/README.md` §5)

The public API: `/api/v1` exactly as `docs/ms2/api/openapi.yaml` (contract: `docs/ms2/frontend-contract.md` §4).
Shared-password session (argon2id hash, signed HttpOnly cookie), jobs on the Redis queue with events the browser
polls, rate limits, imagery chips, regions. Serves the built frontend (`src/frontend` dist/) or a small test page.
Details: `docs/ms2/agent.md`. API keys and the agent API (`/api-key`, `/agent/messages`, Bearer key, $2 hard limit
per account): `docs/api-keys.md`, code in `agent_api.py` and `apikeys.py`.

## Run

```bash
uv run uvicorn earthgrep_api.app:app --reload --port 9000   # needs Redis (REDIS_URL)
make up                                                      # whole stack, password "dev", http://localhost:9000
make openapi                                                 # generated spec vs the contract (oasdiff)
```
