# API keys and the agent API

Since API 1.3.12 (26 Nov 2026); `results=shown|all` since 1.3.13; example rows since 1.4.1. Code: `src/api/earthgrep_api/agent_api.py` (routes), `apikeys.py` (key store),
migration `0013_api_keys.sql`, the per-message cap in `src/agents/earthgrep_agents/v2/meter.py` (`cap_message`).
Contract: `docs/ms2/api/openapi.yaml` (`/api-key`, `/agent/messages`). Decision D43 in `decisions.md`.

## What it is

Every account can make one API key. With the key, your own code can ask the Earthgrep agent a question and get
back the agent's final text plus the results as JSON. You get the same results as in the app.

- **One key per account.** Make it in the app: account menu, then **API key**, then **Make a key**. The full key
  (`eg_...`) is shown once. The server stores only its sha256 hash.
- **Regenerate** replaces the key. The old key stops at once. **Delete** stops it without a new one.
- **Hard spend limit.** All API messages of an account together cost at most `limit_usd`. The default is $2
  (`EARTHGREP_API_KEY_LIMIT_USD`). Spend stays with the account, so a new key does not reset it. The panel shows
  spent, limit and left. To raise the limit for one account, change the value in the database:
  `UPDATE api_keys SET limit_usd = 5 WHERE user_id = '...'`.
- **One message at a time per key.** A second message while one runs gets `409 busy`.
- API messages count toward the same limits as app messages (30 per user per hour, 300 per day in total).
- API chats are ordinary chats of the account, so they show in the app's chat list. `app_url` in the answer opens
  the chat with the map and the images.

## How to call it

```bash
KEY=eg_...   # from the app: account menu → API key
curl -s https://dev.earthgrep.com/api/v1/agent/messages \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"agent": "default", "text": "solar farms in Arizona", "wait_s": 60}'
```

Body of `POST /api/v1/agent/messages`:

| field | | |
|---|---|---|
| `agent` | required | which agent answers: `default` (the search agent) or `massachusetts` (Massachusetts only, MassGIS aerials and parcels). A follow-up must name the chat's agent, else 409 `agent_mismatch`. |
| `text` | required | the question, 1 to 500 characters |
| `chat_id` | optional | continue an earlier chat (a follow-up such as "and in Maine"). Without it a new chat starts. |
| `wait_s` | optional | wait up to this many seconds for the answer, 0 to 60, default 30 |
| `results` | optional | `shown` (default): the places the agent showed, as on the map, `sure_yes` first. `all`: every result of the round in rank order. `GET /agent/messages/{id}?results=all` works the same. |

Agent runs often take several minutes, and Cloudflare cuts any request at 100 s. So the call waits at most
`wait_s`:

- **200**: the agent finished. The answer has the final text and the results.
- **202**: the agent is still working. Ask again with `GET /api/v1/agent/messages/{message_id}?wait_s=60` until
  the status is `done`, `failed` or `cancelled`.

```bash
curl -s "https://dev.earthgrep.com/api/v1/agent/messages/$MESSAGE_ID?wait_s=60" -H "Authorization: Bearer $KEY"
```

The answer (`AgentReply`):

```json
{
  "message_id": "9f1c...",
  "chat_id": "3b0e...",
  "agent": "default",
  "status": "done",
  "text": "I found 41 solar farms in Arizona ...",
  "kind": "results",
  "cost_usd": 0.62,
  "search_id": "a7d2...",
  "results": {
    "attribution": "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind ...",
    "selection": "shown",
    "count": 23,
    "total": 100,
    "results": [
      {"ref": "r1.1", "rank": 1, "tier": "sure_yes", "lon": -112.86, "lat": 33.36, "search_score": 0.91,
       "check_score": 0.95, "reason": "...", "region": "US-AZ", "resolution_m": 40, "year": 2025, "...": "..."}
    ]
  },
  "app_url": "https://dev.earthgrep.com/app/c/3b0e...",
  "created_at": "...",
  "key": {"spent_usd": 0.62, "limit_usd": 2.0, "left_usd": 1.38}
}
```

By default `results` has the places the agent showed on the map (`selection: "shown"`). They are sorted by tier
(`sure_yes`, `likely_yes`, `unsure`, `unchecked`, `likely_no`), then by rank. Places checked as clearly not the
thing are left out, as on the map. After them come the search's example places whose check was unsure: the map
shows them with every round, and the agent's text counts them. These rows have `example: true`, a ref `e1`, `e2`,
... and rank numbers after the round's last (since 1.4.1). So `count` is the number of places on the map. `total` says how many results the round has. With `results: "all"` you get
every result of the round in rank order (`selection: "all"`). The rows are the same as in the JSON export.
`results` is `null` when the answer has no search, for example a question back to you.

Errors use the usual shape `{"error": {"code", "message", "retry_after_s", "details"}}`:

| status | code | when |
|---|---|---|
| 401 | `unauthenticated` | no key, a wrong key, a replaced or deleted key, or a disabled account |
| 402 | `spend_limit_reached` | less than $0.05 left of the account's limit |
| 403 | `email_unverified` | the account has not opened its email link yet (same rule as the app) |
| 404 | `not_found` | `chat_id` or `message_id` is not this account's |
| 409 | `busy` | the key has a message running (`details.message_id` names it) |
| 422 | `validation_error` | no `agent`, an unknown agent, `text` empty or too long, `wait_s` over 60 |
| 429 | `rate_limited` | the hourly or daily message limit |
| 503 | `search_unavailable`, `agent_unavailable` | search is starting, or the server runs the old MS2 agent |

## How the hard limit works

1. Spend = the sum of the cost ledger (`llm_calls.usd`) of the jobs that came in through the key
   (`api_key_jobs`). Every model call is in the ledger, checks included.
2. Before a message starts, the API takes `left = limit_usd - spend`. Below $0.05 it answers 402.
3. The job carries `options.budget_usd = left`. The worker lowers the message budget to it and caps the meter for
   this message (`AnthropicMeter.cap_message`). App messages stop only the agent's own calls at their budget, and a
   running check always finishes. An API message stops **every** call at the cap, checks too. A check past the cap
   leaves its places unchecked, and the agent ends with "I stopped here: this message reached its time or cost
   limit."
4. The meter reserves an upper estimate before each call, so the cap holds against the estimate. The real cost of
   the last call can differ from its estimate by a few cents at most.
5. One message at a time per key (Redis lock `apikey:open:{user_id}`), so two messages can never each spend the
   rest.

## Keys in the app

`GET /api/v1/api-key` (logged in) gives `exists`, `prefix`, `created_at`, `last_used_at`, `limit_usd`,
`spent_usd` and `left_usd`. `POST /api/v1/api-key` makes or replaces the key and answers it once in `key`.
`DELETE /api/v1/api-key` deletes it. Both need the `X-Earthgrep-Client` header, like every app write.
