# MS2 integration, 20 Oct 2026: everything on `milestone2`, live, tested in a browser

**Result:** `milestone2` (`800cc77`) runs on both App VMs and `800da6e` on the Core VM; the web app is served at
https://app.earthgrep.com; the agent reads OpenStreetMap from PostGIS on `eg-geo`. Eight queries through the real web
app all finished in 29–50 s, at $0.057–0.082 each. Raw output: [logs/integration-deploy.txt](logs/integration-deploy.txt),
[logs/integration-browser.txt](logs/integration-browser.txt), [logs/integration-query-runs.txt](logs/integration-query-runs.txt).

## What landed

| PR | What | Merged (UTC) | Commit |
|---|---|---|---|
| #18 | imagery: direct NAIP reads, `typical_size_m` / `merge_m`, stale-job sweeper | 17:34 | `f92cd62` |
| #19 | geo: PostGIS backend for `osm_find`, `connect-geo.sh`, Geo VM infra | 17:44 | `800da6e` |
| #20 | contract 1.1.0: schemas for the `tool`, `seeds`, `check` events; `details.chip_id` | 17:53 | `800cc77` |

Each was squash-merged after updating it from `milestone2` and a fully green CI (18 jobs, incl. the PostGIS test, the
contract check and gitleaks). For #20 the API gained the pydantic models `ToolData`, `Seed`, `SeedsData` and
`CheckData`, which match what the harness already emits, so FastAPI's generated spec now has every schema of the
1.1.0 contract (oasdiff: 0 errors). The full suite on the merged state: 290 passed, 10 skipped.

Contract 1.1.0 checked against the backend: the `tool`, `seeds` and `check` events carry the documented fields
(`src/agents/earthgrep_agents/harness.py`); the plan has `typical_size_m`; `GET /api/v1/chips/{chip_id}` serves the
checked images (24 of 25 loaded in the browser for golf courses); `/concepts` returns `example_prompts`; the
frontend polls up to 10 minutes. One oasdiff warning remains: the contract names `details.chip_id`, while the API
types `details` as a free object (the field is sent; `harness.py` `_site_feature`).

## Deploys

| VM | Before | After | Check |
|---|---|---|---|
| `eg-core` | `66f3f72` | `800da6e` | search `/health` ok, build `aef-v1-2024-l40-k65536-20261019T2342Z` |
| `eg-app-1` | `b235560` | `800cc77` | `/api/v1/health` ok after 10 s; `GET /` is the built web app |
| `eg-app-2` | `b235560` | `800cc77` | same |

`infra/gcp/connect-geo.sh milestone2` then set `EARTHGREP_OSM_BACKEND=postgis` on both App VMs; its smoke query
(golf courses in MA) was answered by PostGIS in 286 ms and 311 ms, without fallback.

## Browser test (Playwright, headless Chromium)

`scripts/e2e_browser.mjs`: landing → Try now → password (read from a file) → app → query → wait for job status `done`
→ click the first place. Checked: the map shows the sites, the place card shows the image the agent checked, the
progress list shows the agent's steps (6–8 per query).

### Three demo queries, one session

| Query | Worker | Time s | First results s | Seeds kept | Checks confirmed / rejected / unsure | Sites | USD |
|---|---|---|---|---|---|---|---|
| golf courses in Massachusetts | eg-app-1 | 29 | 15 | 12/12 | 24 / 0 / 1 | 25 | 0.057 |
| quarries in Pennsylvania | eg-app-1 | 37 | 19 | 12/12 | 18 / 3 / 4 | 22 | 0.075 |
| solar farms in Arizona | eg-app-2 | 40 | 25 | 10/12 | 3 / 21 / 1 | 4 | 0.074 |

### Five queries at once, five sessions

Submitted within 3 s (18:06:08–18:06:11 UTC).

| Query | Worker | Time s | First results s | Checks confirmed / rejected / unsure | Sites | USD |
|---|---|---|---|---|---|---|
| golf courses in Rhode Island | eg-app-2 | 35 | 18 | 18 / 4 / 3 | 21 | 0.073 |
| golf courses in Connecticut | eg-app-1 | 44 | 20 | 24 / 0 / 1 | 25 | 0.071 |
| quarries in Vermont | eg-app-1 | 45 | 22 | 18 / 3 / 4 | 22 | 0.075 |
| quarries in Ohio | eg-app-1 | 48 | 28 | 18 / 5 / 2 | 20 | 0.074 |
| solar farms in North Carolina | eg-app-1 | 50 | 27 | 21 / 4 / 0 | 21 | 0.078 |

Both App VMs took jobs (4 on `eg-app-1`, 1 on `eg-app-2`): each worker runs 4 jobs at a time, and the "prefer an idle
worker" rule hands back a fresh job only once, so the first worker kept 4 of 5. Parallel jobs took 35–50 s versus
29–40 s alone. Total Anthropic cost of the test: $0.66 for 9 jobs (one extra from a first test run that stopped
waiting at the preliminary results; the job itself finished normally).

### Screenshots (`screenshots/`, PNG, ≤ 1 MB)

| File | What |
|---|---|
| [app-01-landing.png](screenshots/app-01-landing.png) | landing page |
| [app-02-password.png](screenshots/app-02-password.png) | password page |
| [app-03-running-golf-ma.png](screenshots/app-03-running-golf-ma.png) | a running query: plan, OSM seeds (359 in MA, 539 ms) |
| [app-04-results-golf-ma.png](screenshots/app-04-results-golf-ma.png) | results: 25 golf courses on the map, summary |
| [app-05-site-golf-ma.png](screenshots/app-05-site-golf-ma.png) | one site: outline, the checked aerial image, verdict |
| [app-06-results-quarries-pa.png](screenshots/app-06-results-quarries-pa.png), [app-07-site-quarries-pa.png](screenshots/app-07-site-quarries-pa.png) | quarries in Pennsylvania |
| [app-08-results-solar-az.png](screenshots/app-08-results-solar-az.png), [app-09-site-solar-az.png](screenshots/app-09-site-solar-az.png) | solar farms in Arizona (only 4 sites kept) |
| [app-10-results-solar-nc-parallel.png](screenshots/app-10-results-solar-nc-parallel.png) | solar farms in North Carolina, from the parallel run |

## What this shows

- **Speed.** With direct imagery and PostGIS a query is done in 30–50 s (first results after 15–28 s), versus 3–5
  minutes before the imagery fix ([agent.md](agent.md)). OSM seeds now take 0.2–1.3 s warm and up to 7 s for a cold
  state; a cold Overpass call took 30 s for the same Arizona query in the morning (`query_runs`, 08:21 UTC).
- **Quality.** Golf courses (18–24 of 25 confirmed) and quarries (18 of 25) work; solar farms in North Carolina too
  (21 of 25). **Solar farms in Arizona do not** (3 of 25 confirmed; 21 rejected), as in the morning (5 of 25): in the
  desert, panels look like other bare flat land at 40 m. For a live demo use golf courses, quarries, or solar farms in
  the East.
- **Load.** Five simultaneous queries on two App VMs: no failures, about 10 s slower each.

## Not done here

- `earthgrep.com` and `www.earthgrep.com` still serve the Cloudflare Pages landing page (checked 18:05 UTC); the
  tunnel routes to `http://api:9000` are a dashboard step for Linus ([infra/README.md](../../infra/README.md)). The
  browser smoke test there is still to do once they exist.
- The temporary `whoami` service and its route stay for the MS2 screenshots.
