# Earthgrep frontend: build brief and API contract (MS2)

**For:** the frontend owner and his AI coding agents. **Also binding for:** Alvin (API and agent workers).
**Status:** plan of record for MS2 (due Tue 20 Oct 2026, 21:00 ET). Written 19 Oct 2026, evening.
**Read this whole file before writing code.** Section 4 (the API contract) is the part that must not drift.

---

## 0. TL;DR for the agent

- Build a **static single-page app**: **Vite + React + TypeScript + MapLibre GL JS + Tailwind CSS**. No Next.js, no server-side rendering, no Node server in production. Output is `dist/`.
- It lives in the monorepo at **`src/frontend/`** (replace the placeholder that is there now).
- It talks to the backend **only** through relative URLs under **`/api/v1/...`** (never a full `https://...` URL).
- The API contract is **`docs/ms2/api/openapi.yaml`** (full text in section 4.9). TypeScript types are **generated** from it with `openapi-typescript`. Never hand-write API types.
- Until the backend exists, **MSW (Mock Service Worker)** in the browser answers `/api/v1/*` exactly as the spec says, including slow progress, errors and an expired session.
- A query is a **job**: `POST /api/v1/jobs` returns a `job_id` at once; the UI **polls** `GET /api/v1/jobs/{job_id}?after={last_seq}` and receives **events** (status, plan, agent messages, results, errors). Render events as they arrive. **Ignore event types and fields you don't know.**
- Access is a **shared password**, not user accounts: `POST /api/v1/session {password}` sets an HttpOnly cookie. The frontend never sees or stores the cookie, never hardcodes the password.
- Work on branch **`ms2/frontend`**, open PRs into **`milestone2`**. Never push to `main` or `milestone2` directly.

---

## 1. What Earthgrep is (enough context to build the UI)

Earthgrep is a semantic search engine over the Earth. Google's AlphaEarth model gives every 10 m patch of land 64 numbers describing what the place is like. We store those (at 40 m resolution, contiguous US, year 2024) in a clustered index, split by US state.

A user types something like **"golf courses in Massachusetts"**. An AI agent (Claude Haiku) turns that into a **concept** (`golf_course`) and **regions** (`US-MA`). The search service finds the 40 m cells most similar to that concept's vector, merges neighbouring cells into **sites**, and returns them ranked. The UI shows the sites on a map and in a list, plus what the agent said along the way.

**MS2 limits the UI must handle gracefully:**
- Only about 10 concepts exist (golf course, solar plant, parking, retail, farmland, wood, park, …). `GET /api/v1/concepts` returns the real list. Anything else ends with the error code `concept_unknown`, which carries the list of available concepts so the UI can suggest them.
- Regions are whole US states (ids like `US-MA`, `US-TX`). Contiguous US only.
- Results are **similar places, not verified facts**. Some will be wrong. The UI must not imply certainty (see `similarity` in 4.6).
- A query normally finishes in **1.5–3 s**; whole-US queries a bit longer. Later (MS3) agent runs can take **minutes**, with more events (image checks, refined results). The event design in section 4 exists so that the UI does not need to change for that.

---

## 2. The system around the frontend (so you know what you are connecting to)

```
Browser ──HTTPS──> app.earthgrep.com (Cloudflare)
                      │  tonight: tunnel → API on the App VM, which also serves the built frontend
                      │  from Tue: Cloudflare Worker serves dist/ itself, forwards only /api/* to the tunnel
                      ▼
               App VM: api :9000  ──Redis queue──>  agent workers ──> search (Core VM) + Claude
                      │
                      └── Postgres / Redis on the Core VM
```

What matters for the frontend:
- **Same origin.** Page and API are always on the same host (`app.earthgrep.com`). That is why all calls are relative (`/api/v1/...`) and why there is no CORS setup.
- **No server of your own.** In production nothing runs your code except the browser. Tonight the API serves `dist/`; from Tuesday Cloudflare does.
- **Jobs are asynchronous.** The API never waits for the search. It queues a job and returns its id. Workers on any App VM process it.
- **Identity = a session cookie** set after the password. Jobs belong to the session that created them.

---

## 3. What to build

### 3.1 Pages and routes (React Router, client-side)

| Route | What it shows |
|---|---|
| `/` | **Landing page.** Short, minimal copy (we are in stealth: no team names, no technical details, no investor-style claims). One primary button **"Try now"** → `/try`. Add `<meta name="robots" content="noindex">` for MS2. |
| `/try` | **Password screen** if `GET /api/v1/session` says not authenticated; otherwise go straight to `/app`. One password field, a submit button, a clear error on a wrong password, a "too many attempts, wait N s" message on 429. |
| `/app` | **The product:** chat panel + map + results. If the session is missing or expires, go back to `/try` (keep the typed draft). |
| `/app/c/:conversationId` (optional) | Same as `/app`, with a specific conversation loaded from local storage. |

`earthgrep.com` itself: Linus decides whether it redirects to `app.earthgrep.com/` or keeps a separate page with a link to it. Build the landing page inside this app at `/` either way.

### 3.2 The `/app` screen

Desktop layout: chat panel on the left (~400 px), map filling the rest, a collapsible results list. Mobile (≥ 360 px wide): map on top, chat as a bottom sheet. It must be usable on a phone; it does not need to be beautiful there for MS2.

**Chat panel**
- Message list: user messages, and for each job, the **agent's events rendered in order**: a progress line that updates (`status`), a short "understood as: Golf course in Massachusetts" chip (`plan`), agent text (`message`, markdown rendered safely), a result summary card (`results`: "23 sites found, best similarity 0.82, searched Massachusetts exactly in 1.1 s"), errors (`error`).
- Input box (max 500 characters, counter near the limit), send on Enter, Shift+Enter for a new line, disabled while a job of this conversation is running (MS2: one job at a time per conversation).
- **Default prompt chips** under the empty chat: built from `GET /api/v1/concepts` → each concept's `example_prompts`. Clicking one fills and sends it.
- "New chat" button: new `conversation_id`, empty chat, cleared map.

**Map (MapLibre GL JS)**
- Basemap: **OpenFreeMap** (`https://tiles.openfreemap.org/styles/liberty` or `positron`), no API key. Do **not** use `tile.openstreetmap.org` (its usage policy forbids app traffic). Satellite imagery is out of scope for MS2.
- One GeoJSON source per result set. Draw sites as circles, size or colour by `rank` within the set; draw `outline` polygons when present.
- Click a site → highlight it, open the **site details panel**, scroll the list to it. Hover → tooltip with rank and similarity.
- After results arrive, fit the map to the result's `bbox`.
- Region context: when a `plan` event names regions, show which states were searched (a label is enough; state outlines are optional).

**Results list and site details panel**
- List: rank, similarity (formatted with 2 decimals), region, area (ha), verification badge. Sorted by rank. Synced with the map (hover/click both ways).
- Details panel: everything in the site's properties: coordinates (copy button), area, cell count, verification status and reason, links (Google Maps opens in a new tab), and **every key in `details`** rendered as a generic key/value table (values may be strings, numbers, booleans, arrays or nested objects; render nested ones as indented JSON). This is where future agent information shows up without UI changes.

**States the UI must handle (each needs a visible, friendly message)**

| Situation | How it reaches the UI | UI behaviour |
|---|---|---|
| Job queued / running | `status` events | progress line with the phase in words ("Understanding your question…", "Searching Massachusetts…") |
| No sites | `results` with 0 features | "No similar places found" + suggest another region |
| Unknown concept | job `failed`, error `concept_unknown` with `details.available` | show the message and the available concepts as clickable chips |
| Unknown region | job `failed`, error `region_unknown` | show message; suggest "contiguous US states only" |
| Rate limited | HTTP 429 with `retry_after_s` | disable send, countdown |
| Search loading / down | HTTP 503 or job error `search_unavailable` | banner "Search is starting up, try again in a few minutes" |
| Session expired | HTTP 401, **or** a non-JSON response, **or** a fetch that fails (redirect) | go to `/try`, keep the draft text |
| Job takes > 90 s | polling timeout | "Still working…" + "Keep waiting" button that resumes polling with the same `job_id` |
| Network error | fetch throws | retry with backoff; after 3 failures show "Connection problem" with a retry button |

### 3.3 Local state and persistence

- `conversation_id`: a UUID v4 generated in the browser (`crypto.randomUUID()`), created on first message or "New chat".
- Conversations are stored **in `localStorage` only** for MS2 (key `eg.conversations.v1`): the list of messages with their `job_id`s and the last received events. Wrap every access in `try/catch`; the app must work if storage is unavailable.
- On reload, for any job that was not finished, resume polling with its `job_id` (results expire on the server after 24 h; a 404 then means "expired", show that).
- Keep **full site objects** in React state. Give MapLibre only **flat** feature properties (`site_id`, `rank`, `similarity`, `verification_status`), because MapLibre turns nested properties into strings. Look up the full object by `site_id` on click.

---

## 4. The API contract (binding for frontend and backend)

### 4.1 General rules

- Base path: **`/api/v1`**. All paths below are relative to it. The frontend uses relative URLs only.
- JSON in, JSON out, UTF-8. Times are ISO 8601 UTC strings (`2026-10-20T14:03:11Z`).
- All coordinates are **WGS84 `[longitude, latitude]`** (GeoJSON order). Never lat/lon.
- Every request from the frontend sends the header **`X-Earthgrep-Client: web/1`**. The API rejects `POST`/`DELETE` without it (cheap CSRF protection together with the `SameSite=Lax` cookie).
- **Forward compatibility, both directions:**
  - The backend may **add** fields, event types, error codes and enum values at any time. The frontend **must ignore** unknown fields and event types, and show unknown error codes with their `message`.
  - The backend never **renames or removes** a field in `v1`. A breaking change means `/api/v2`.
  - The frontend never sends fields that are not in the spec.
- Error responses always have the body `{"error": {"code": "...", "message": "...", "retry_after_s": null, "details": {}}}` (section 4.7).

### 4.2 Session (shared password)

There are no user accounts in MS2. One shared password (Linus hands it out) unlocks the app.

- `GET /session` → `200 {"authenticated": true|false, "expires_at": "...|null"}`. Never 401.
- `POST /session` with `{"password": "..."}` →
  - `204` and a `Set-Cookie: eg_session=...; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=604800`;
  - `401` with code `invalid_password`;
  - `429` with code `rate_limited` after 10 attempts per IP per 10 minutes.
- `DELETE /session` → `204`, clears the cookie.
- The cookie is a signed token holding a random session id. **The frontend never reads it** (it is HttpOnly) and never sends any user id of its own. The session id is what jobs, rate limits and query logs are attached to.
- Every endpoint except `/health` and `/session` requires the cookie and returns `401 unauthenticated` without it.

**Backend notes (Alvin):** store only a hash of the password in the App VM's `.env` (`EARTHGREP_APP_PASSWORD_HASH`, argon2 or bcrypt). Sign cookies with `EARTHGREP_SESSION_SECRET` (same value on every App VM, so any copy accepts any cookie). This replaces Cloudflare Access for end users in the MS2 infrastructure doc; Access remains only for the origin hostname from Tuesday.

### 4.3 Jobs

**Create:** `POST /jobs`

```json
{
  "text": "golf courses in Massachusetts",
  "conversation_id": "5f0c2a9e-0d7b-4e57-9a0c-1d2b3c4d5e6f",
  "client_msg_id": "b1c2d3e4-f5a6-4b7c-8d9e-0f1a2b3c4d5e",
  "options": { "regions": null, "k": null }
}
```

- `text`: 1–500 characters.
- `conversation_id`, `client_msg_id`: UUIDs from the browser. `client_msg_id` is new for every message the user sends.
- `options` (optional): `regions` (list of region ids, overrides what the agent reads from the text; max 10) and `k` (number of sites wanted, 1–200, default chosen by the agent, usually 100). The MS2 UI may leave both `null`.

Responses:
- `202` → `{"job_id": "...", "status": "queued", "conversation_id": "...", "client_msg_id": "...", "created_at": "..."}`.
- **Idempotent:** the same `client_msg_id` from the same session again returns `200` with the **same** job instead of creating a second one. So the frontend can safely retry a send that timed out.
- `401`, `422` (`validation_error`), `429` (`rate_limited`, with `retry_after_s`), `503` (`search_unavailable`).

**Read:** `GET /jobs/{job_id}?after={seq}`

- Returns the job with only the events whose `seq` is greater than `after` (default `0`, meaning all).
- `404 not_found` if the job does not exist, has expired (24 h), **or belongs to another session**. Never 403.

```json
{
  "job_id": "8a3e…",
  "conversation_id": "5f0c…",
  "client_msg_id": "b1c2…",
  "text": "golf courses in Massachusetts",
  "status": "running",
  "created_at": "2026-10-20T14:03:11Z",
  "updated_at": "2026-10-20T14:03:12Z",
  "last_seq": 3,
  "events": [ { "seq": 2, "type": "status", "at": "...", "data": { "phase": "parsing", "detail": null } },
              { "seq": 3, "type": "plan",   "at": "...", "data": { "...": "..." } } ]
}
```

- `status`: `queued` → `running` → `done` or `failed`. `done` and `failed` are **terminal**: stop polling.
- `last_seq`: the highest event `seq` that exists so far. Use it as the next `after`.
- A `done` job has at least one `results` or `message` event. A `failed` job has exactly one `error` event, normally the last.

### 4.4 Events

Every event: `{"seq": <int, starts at 1, +1 each>, "type": "<string>", "at": "<time>", "data": {...}}`. Append-only: an event is never changed after it is sent.

| `type` | `data` | Meaning / how to render |
|---|---|---|
| `status` | `{"phase": "queued"\|"parsing"\|"searching"\|"verifying"\|"done"\|"failed", "detail": string\|null}` | progress line; `detail` is optional human text such as "Massachusetts, exact scan" |
| `plan` | `{"concept": "golf_course", "concept_label": "Golf course", "regions": ["US-MA"], "k": 100, "layer": "l40-2024"}` | "Understood as: Golf course in Massachusetts" chip |
| `message` | `{"role": "agent"\|"system", "text": "...", "format": "plain"\|"markdown"}` | agent text in the chat; render markdown **without raw HTML** (react-markdown, no `rehype-raw`) |
| `results` | `{"result_id": "...", "replaces": string\|null, "sites": <FeatureCollection>, "bbox": [minLon, minLat, maxLon, maxLat] \| null, "truncated": bool, "stats": {…}}` | draw on the map and list; if `replaces` names an earlier `result_id`, swap that set out (MS3 refinement) |
| `error` | the error object from 4.7 (`code`, `message`, `retry_after_s`, `details`) | error message in the chat; see 3.2 for special codes |

MS3 will add types (for example `check` for image verification). **Unknown types: ignore silently** (log once to the console in development).

`results.stats`: `{"layer": "l40-2024", "build_id": "...", "mode": "exact"|"clusters", "regions": ["US-MA"], "cells_scanned": 17000000, "bytes_read": 1224000000, "ms_total": 2140, "ms_search": 1010}`. Show a one-line summary; all of it in a collapsible "details" view.

### 4.5 Polling rules

1. After `POST /jobs` returns, poll `GET /jobs/{job_id}?after={last_seq}`.
2. Interval: every **500 ms** for the first 10 s, then every **2 s**.
3. Stop on `done` or `failed`. After **90 s** without a terminal status, stop and show "Still working…" with a "Keep waiting" button that restarts polling with the same `job_id` and `last_seq`.
4. Only one poll in flight per job. Stop polling when the conversation is left or the tab is hidden for more than 60 s; resume when visible.
5. Later (MS3) the same events will also come over Server-Sent Events. Keep transport in one module (`src/api/jobs.ts`) so swapping polling for SSE touches one file.

### 4.6 Sites (the result format)

`results.sites` is a GeoJSON FeatureCollection. Each feature:

```json
{
  "type": "Feature",
  "id": "s_8a3e_001",
  "geometry": { "type": "Point", "coordinates": [-71.2034, 42.3512] },
  "properties": {
    "site_id": "s_8a3e_001",
    "rank": 1,
    "similarity": 0.8234,
    "region": "US-MA",
    "cell_count": 312,
    "area_m2": 499200,
    "outline": null,
    "verification": { "status": "unverified", "confidence": null, "reason": null },
    "links": { "google_maps": "https://www.google.com/maps/@42.3512,-71.2034,16z" },
    "details": {}
  }
}
```

- `geometry` is **always a Point**: the site's centre.
- `outline`: optional GeoJSON `Polygon` (or `null`) for the site's extent, inside `properties`, because a feature can have only one geometry.
- `rank`: 1 = best, unique within a result set.
- **`similarity`**: cosine similarity between the concept vector and the site's best cell, range **−1 to 1**, typically 0.3–0.95. It is **not a probability or a confidence**. Show the number with 2 decimals; if the UI wants a bar, scale it **within the current result set** (best = full bar). Never label it "confidence" or "%".
- `area_m2` = `cell_count × 1600` (each cell is 40 m × 40 m). Show it in hectares.
- `verification.status`: `unverified` in MS2; later also `confirmed`, `rejected`, `uncertain`, with `confidence` (0–1, from the vision check) and `reason` (text).
- `links`: known keys `google_maps`; more may appear (render any key as a link if the value is a URL).
- `details`: free-form object the agent may fill (MS3: land cover, nearest road, image check notes…). Render generically.

### 4.7 Errors

HTTP body: `{"error": {"code": "...", "message": "human readable", "retry_after_s": null, "details": {}}}`.

| HTTP | `code` | When |
|---|---|---|
| 401 | `unauthenticated` | no or invalid session cookie |
| 401 | `invalid_password` | wrong password at `POST /session` |
| 404 | `not_found` | unknown, expired or someone else's job |
| 422 | `validation_error` | bad input; `details.fields` lists problems |
| 429 | `rate_limited` | too many requests; `retry_after_s` set |
| 503 | `search_unavailable` | search is loading its index or down |
| 500 | `internal` | anything else |

Job-level codes (inside an `error` event of a `failed` job): `concept_unknown` (`details.available`: `[{"id": "golf_course", "label": "Golf course"}, …]`), `region_unknown` (`details.region`), `search_unavailable`, `llm_unavailable`, `internal`.

**Expired session rule:** a request can also come back as an HTML page or a failed fetch (for example if Cloudflare redirects). Rule: **any `/api` response that is not `application/json`, or a fetch that throws on a redirect, is treated like 401** → go to `/try`.

Rate limits (MS2, enforced by the API): 30 jobs per session per hour, 300 jobs per day in total, 10 password attempts per IP per 10 minutes.

### 4.8 Helper endpoints

- `GET /health` (no cookie) → `{"status": "ok"|"degraded"|"down", "search": "up"|"loading"|"down", "layer": "l40-2024", "build_id": "...|null", "version": "git sha"}`. The UI may show a small status dot; `search: "loading"` → banner.
- `GET /concepts` → `{"layer": "l40-2024", "concepts": [{"id": "golf_course", "label": "Golf course", "description": "...", "example_prompts": ["golf courses in Massachusetts", "golf courses near Denver"]}]}`.
- `GET /regions` → `{"regions": [{"id": "US-MA", "name": "Massachusetts", "country": "US", "bbox": [-73.51, 41.24, -69.93, 42.89]}]}`.

### 4.9 `docs/ms2/api/openapi.yaml` (copy this file verbatim into the repo)

```yaml
openapi: 3.1.0
info:
  title: Earthgrep API
  version: 1.0.0-ms2
  description: >
    Contract between the Earthgrep frontend and the API (MS2). Additive changes only within v1.
    Clients must ignore unknown fields, event types and enum values.
servers:
  - url: /api/v1
security:
  - sessionCookie: []
paths:
  /health:
    get:
      operationId: getHealth
      security: []
      responses:
        "200":
          description: Service health
          content:
            application/json:
              schema: { $ref: "#/components/schemas/Health" }
  /session:
    get:
      operationId: getSession
      security: []
      responses:
        "200":
          description: Whether this browser has a valid session
          content:
            application/json:
              schema: { $ref: "#/components/schemas/Session" }
    post:
      operationId: createSession
      security: []
      parameters:
        - $ref: "#/components/parameters/ClientHeader"
      requestBody:
        required: true
        content:
          application/json:
            schema: { $ref: "#/components/schemas/SessionCreate" }
      responses:
        "204":
          description: Logged in; sets the eg_session cookie
          headers:
            Set-Cookie:
              schema: { type: string }
        "401": { $ref: "#/components/responses/Error" }
        "422": { $ref: "#/components/responses/Error" }
        "429": { $ref: "#/components/responses/Error" }
    delete:
      operationId: deleteSession
      parameters:
        - $ref: "#/components/parameters/ClientHeader"
      responses:
        "204": { description: Logged out }
  /concepts:
    get:
      operationId: listConcepts
      responses:
        "200":
          description: Concepts available in the current layer
          content:
            application/json:
              schema: { $ref: "#/components/schemas/ConceptList" }
        "401": { $ref: "#/components/responses/Error" }
  /regions:
    get:
      operationId: listRegions
      responses:
        "200":
          description: Searchable regions
          content:
            application/json:
              schema: { $ref: "#/components/schemas/RegionList" }
        "401": { $ref: "#/components/responses/Error" }
  /jobs:
    post:
      operationId: createJob
      parameters:
        - $ref: "#/components/parameters/ClientHeader"
      requestBody:
        required: true
        content:
          application/json:
            schema: { $ref: "#/components/schemas/JobCreate" }
      responses:
        "202":
          description: Job queued
          content:
            application/json:
              schema: { $ref: "#/components/schemas/JobCreated" }
        "200":
          description: Duplicate client_msg_id from the same session; the existing job
          content:
            application/json:
              schema: { $ref: "#/components/schemas/JobCreated" }
        "401": { $ref: "#/components/responses/Error" }
        "422": { $ref: "#/components/responses/Error" }
        "429": { $ref: "#/components/responses/Error" }
        "503": { $ref: "#/components/responses/Error" }
  /jobs/{job_id}:
    get:
      operationId: getJob
      parameters:
        - name: job_id
          in: path
          required: true
          schema: { type: string }
        - name: after
          in: query
          required: false
          schema: { type: integer, minimum: 0, default: 0 }
      responses:
        "200":
          description: The job with events whose seq > after
          content:
            application/json:
              schema: { $ref: "#/components/schemas/Job" }
        "401": { $ref: "#/components/responses/Error" }
        "404": { $ref: "#/components/responses/Error" }
components:
  securitySchemes:
    sessionCookie:
      type: apiKey
      in: cookie
      name: eg_session
  parameters:
    ClientHeader:
      name: X-Earthgrep-Client
      in: header
      required: true
      schema: { type: string, example: web/1 }
  responses:
    Error:
      description: Error
      content:
        application/json:
          schema: { $ref: "#/components/schemas/ErrorResponse" }
  schemas:
    ErrorResponse:
      type: object
      required: [error]
      properties:
        error: { $ref: "#/components/schemas/ErrorBody" }
    ErrorBody:
      type: object
      required: [code, message]
      properties:
        code:
          type: string
          description: >
            unauthenticated | invalid_password | not_found | validation_error | rate_limited |
            search_unavailable | concept_unknown | region_unknown | llm_unavailable | internal.
            More may be added; show unknown codes with their message.
        message: { type: string }
        retry_after_s: { type: [integer, "null"] }
        details:
          type: object
          additionalProperties: true
    Health:
      type: object
      required: [status, search]
      properties:
        status: { type: string, enum: [ok, degraded, down] }
        search: { type: string, enum: [up, loading, down] }
        layer: { type: [string, "null"] }
        build_id: { type: [string, "null"] }
        version: { type: [string, "null"] }
    Session:
      type: object
      required: [authenticated]
      properties:
        authenticated: { type: boolean }
        expires_at: { type: [string, "null"], format: date-time }
    SessionCreate:
      type: object
      required: [password]
      additionalProperties: false
      properties:
        password: { type: string, minLength: 1, maxLength: 200 }
    Concept:
      type: object
      required: [id, label, example_prompts]
      properties:
        id: { type: string, example: golf_course }
        label: { type: string, example: Golf course }
        description: { type: [string, "null"] }
        example_prompts:
          type: array
          items: { type: string }
    ConceptList:
      type: object
      required: [concepts]
      properties:
        layer: { type: [string, "null"] }
        concepts:
          type: array
          items: { $ref: "#/components/schemas/Concept" }
    Region:
      type: object
      required: [id, name, country]
      properties:
        id: { type: string, example: US-MA }
        name: { type: string, example: Massachusetts }
        country: { type: string, example: US }
        bbox: { $ref: "#/components/schemas/BBox" }
    RegionList:
      type: object
      required: [regions]
      properties:
        regions:
          type: array
          items: { $ref: "#/components/schemas/Region" }
    BBox:
      type: array
      description: "[minLon, minLat, maxLon, maxLat], WGS84"
      items: { type: number }
      minItems: 4
      maxItems: 4
    JobCreate:
      type: object
      required: [text, conversation_id, client_msg_id]
      additionalProperties: false
      properties:
        text: { type: string, minLength: 1, maxLength: 500 }
        conversation_id: { type: string, format: uuid }
        client_msg_id: { type: string, format: uuid }
        options:
          type: [object, "null"]
          additionalProperties: false
          properties:
            regions:
              type: [array, "null"]
              maxItems: 10
              items: { type: string }
            k: { type: [integer, "null"], minimum: 1, maximum: 200 }
    JobStatus:
      type: string
      enum: [queued, running, done, failed]
    JobCreated:
      type: object
      required: [job_id, status, conversation_id, client_msg_id, created_at]
      properties:
        job_id: { type: string }
        status: { $ref: "#/components/schemas/JobStatus" }
        conversation_id: { type: string, format: uuid }
        client_msg_id: { type: string, format: uuid }
        created_at: { type: string, format: date-time }
    Job:
      type: object
      required: [job_id, conversation_id, client_msg_id, text, status, created_at, updated_at, last_seq, events]
      properties:
        job_id: { type: string }
        conversation_id: { type: string, format: uuid }
        client_msg_id: { type: string, format: uuid }
        text: { type: string }
        status: { $ref: "#/components/schemas/JobStatus" }
        created_at: { type: string, format: date-time }
        updated_at: { type: string, format: date-time }
        last_seq: { type: integer, minimum: 0 }
        events:
          type: array
          items: { $ref: "#/components/schemas/Event" }
    Event:
      type: object
      description: >
        Append-only job event. Known types: status, plan, message, results, error.
        Clients must ignore unknown types.
      required: [seq, type, at, data]
      properties:
        seq: { type: integer, minimum: 1 }
        type: { type: string }
        at: { type: string, format: date-time }
        data:
          oneOf:
            - $ref: "#/components/schemas/StatusData"
            - $ref: "#/components/schemas/PlanData"
            - $ref: "#/components/schemas/MessageData"
            - $ref: "#/components/schemas/ResultsData"
            - $ref: "#/components/schemas/ErrorBody"
            - type: object
              additionalProperties: true
    StatusData:
      type: object
      required: [phase]
      properties:
        phase: { type: string, description: "queued | parsing | searching | verifying | done | failed (more may be added)" }
        detail: { type: [string, "null"] }
    PlanData:
      type: object
      required: [concept, regions]
      properties:
        concept: { type: string }
        concept_label: { type: [string, "null"] }
        regions:
          type: array
          items: { type: string }
        k: { type: [integer, "null"] }
        layer: { type: [string, "null"] }
    MessageData:
      type: object
      required: [role, text]
      properties:
        role: { type: string, enum: [agent, system] }
        text: { type: string }
        format: { type: string, enum: [plain, markdown], default: plain }
    ResultsData:
      type: object
      required: [result_id, sites]
      properties:
        result_id: { type: string }
        replaces: { type: [string, "null"] }
        sites: { $ref: "#/components/schemas/SiteCollection" }
        bbox:
          oneOf:
            - $ref: "#/components/schemas/BBox"
            - type: "null"
        truncated: { type: boolean, default: false }
        stats: { $ref: "#/components/schemas/ResultStats" }
    ResultStats:
      type: object
      properties:
        layer: { type: [string, "null"] }
        build_id: { type: [string, "null"] }
        mode: { type: [string, "null"], description: "exact | clusters" }
        regions:
          type: array
          items: { type: string }
        cells_scanned: { type: [integer, "null"] }
        bytes_read: { type: [integer, "null"] }
        ms_total: { type: [integer, "null"] }
        ms_search: { type: [integer, "null"] }
    SiteCollection:
      type: object
      required: [type, features]
      properties:
        type: { type: string, const: FeatureCollection }
        features:
          type: array
          items: { $ref: "#/components/schemas/Site" }
    Site:
      type: object
      required: [type, id, geometry, properties]
      properties:
        type: { type: string, const: Feature }
        id: { type: string }
        geometry: { $ref: "#/components/schemas/PointGeometry" }
        properties: { $ref: "#/components/schemas/SiteProperties" }
    PointGeometry:
      type: object
      required: [type, coordinates]
      properties:
        type: { type: string, const: Point }
        coordinates:
          type: array
          description: "[lon, lat], WGS84"
          items: { type: number }
          minItems: 2
          maxItems: 2
    PolygonGeometry:
      type: object
      required: [type, coordinates]
      properties:
        type: { type: string, const: Polygon }
        coordinates:
          type: array
          items:
            type: array
            items:
              type: array
              items: { type: number }
              minItems: 2
              maxItems: 2
    SiteProperties:
      type: object
      required: [site_id, rank, similarity, region, cell_count, area_m2, verification]
      properties:
        site_id: { type: string }
        rank: { type: integer, minimum: 1 }
        similarity:
          type: number
          minimum: -1
          maximum: 1
          description: Cosine similarity to the concept vector. Not a probability.
        region: { type: string }
        cell_count: { type: integer, minimum: 1 }
        area_m2: { type: number }
        outline:
          oneOf:
            - $ref: "#/components/schemas/PolygonGeometry"
            - type: "null"
        verification: { $ref: "#/components/schemas/Verification" }
        links:
          type: object
          additionalProperties: { type: string }
        details:
          type: object
          additionalProperties: true
    Verification:
      type: object
      required: [status]
      properties:
        status: { type: string, description: "unverified | confirmed | rejected | uncertain (more may be added)" }
        confidence: { type: [number, "null"], minimum: 0, maximum: 1 }
        reason: { type: [string, "null"] }
```

### 4.10 Example: one complete job, as the poller sees it

1. `POST /jobs` → `202 {"job_id": "8a3e…", "status": "queued", …}`
2. Poll `after=0` → `status: "running"`, events:
   - `{seq:1, type:"status", data:{phase:"queued"}}`
   - `{seq:2, type:"status", data:{phase:"parsing"}}`
3. Poll `after=2` → events:
   - `{seq:3, type:"plan", data:{concept:"golf_course", concept_label:"Golf course", regions:["US-MA"], k:100, layer:"l40-2024"}}`
   - `{seq:4, type:"status", data:{phase:"searching", detail:"Massachusetts, exact scan"}}`
4. Poll `after=4` → `status: "done"`, events:
   - `{seq:5, type:"results", data:{result_id:"r1", replaces:null, sites:{…23 features…}, bbox:[-73.4,41.3,-70.0,42.8], truncated:false, stats:{mode:"exact", ms_total:2140, …}}}`
   - `{seq:6, type:"message", data:{role:"agent", text:"I found 23 places in Massachusetts that look like golf courses. The top ones are most similar; lower ranks are less certain.", format:"plain"}}`
   - `{seq:7, type:"status", data:{phase:"done"}}`

Failure example: `{seq:3, type:"error", data:{code:"concept_unknown", message:"I can't search for 'volcanoes' yet.", details:{available:[{id:"golf_course", label:"Golf course"}, …]}}}`, then `{seq:4, type:"status", data:{phase:"failed"}}`, job `status: "failed"`.

---

## 5. Mocks (build against these until the backend exists)

- Use **MSW** (`msw` v2) in the browser, enabled when `VITE_USE_MOCKS=true` (default in `npm run dev`). The production build must not include the mock worker when `VITE_USE_MOCKS` is not `true`.
- Mock data lives in `src/frontend/src/mocks/fixtures/` as JSON that **validates against `openapi.yaml`** (add a unit test that validates every fixture with `ajv` against the spec's schemas).
- The mock must reproduce, with realistic delays:
  - the normal sequence in 4.10, spread over ~2 s (events appear across several polls);
  - a slow whole-US job (~8 s, with an extra `message` event in the middle);
  - `concept_unknown` (any text containing "volcano");
  - `rate_limited` on POST (any text containing "spam"), with `retry_after_s: 20`;
  - `search_unavailable` 503 (text containing "down");
  - expired session: after a toggle in a small dev-only panel, `/api` returns an HTML page with status 200 (to test the non-JSON rule);
  - an MS3-style future event (`type: "check"`), which the UI must ignore without errors;
  - a `results` event with `replaces` (second result set replaces the first);
  - zero results.
- Fake sites: random points inside the requested state's bbox, plausible similarities (0.95 down to 0.4), clearly fake ids. Do not present them as real places in any screenshot or slide.
- Session in mocks: password `dev` works, anything else → 401 `invalid_password`.

---

## 6. Repo, tooling and commands

```
src/frontend/
  package.json            # npm, Node 22 LTS
  vite.config.ts          # dev proxy (see 6.2)
  index.html
  wrangler.jsonc          # from Tue: Cloudflare Worker static assets (see 7)
  worker/index.ts         # from Tue: ~15-line /api forwarder (see 7)
  Dockerfile              # builds dist/ (used by the API image and by make up)
  src/
    api/
      schema.d.ts         # GENERATED by openapi-typescript, committed, never edited by hand
      client.ts           # openapi-fetch client: base "/api/v1", X-Earthgrep-Client header, credentials "same-origin", JSON check
      jobs.ts             # create job, polling loop (the only place that knows about polling)
    mocks/                # MSW handlers + fixtures
    pages/                # Landing, Try (password), App
    components/           # Chat, Map, ResultsList, SiteDetails, …
    state/                # conversations (localStorage), results
```

### 6.1 Scripts (must exist)

| Script | Does |
|---|---|
| `npm run dev` | Vite dev server with mocks on |
| `npm run dev:real` | Vite dev server, mocks off, `/api` proxied to the real backend (6.2) |
| `npm run gen:api` | `openapi-typescript ../../docs/ms2/api/openapi.yaml -o src/api/schema.d.ts` |
| `npm run typecheck` | `tsc --noEmit` |
| `npm run lint` | ESLint + Prettier check |
| `npm test` | Vitest (unit tests, fixture validation, polling logic with fake timers) |
| `npm run build` | `gen:api` check + `vite build` → `dist/` |

Use `openapi-fetch` (types from `schema.d.ts`) for every call, so a contract mismatch is a **compile error**, not a runtime bug.

### 6.2 Talking to the real backend from a laptop (Tue)

`vite.config.ts` proxies `/api` to `EARTHGREP_DEV_BACKEND` (e.g. `https://app.earthgrep.com`), with `changeOrigin: true` and `cookieDomainRewrite: "localhost"`, so the login cookie from the real API is stored for `localhost`. He logs in with the shared password through his local UI.

> **SECURITY — read twice.** Vite copies every environment variable whose name starts with **`VITE_`** into the JavaScript that is shipped to the browser. **No secret, password, token or key may ever be in a `VITE_` variable or anywhere in `src/`.** The only `VITE_` variables allowed are `VITE_USE_MOCKS` and `VITE_APP_VERSION`. Proxy settings such as `EARTHGREP_DEV_BACKEND` are read only in `vite.config.ts` (which runs in Node, not in the browser). If a Cloudflare service token is ever needed for development, it goes in `.env.local` under a name **without** the `VITE_` prefix and is used only in `vite.config.ts`. `.env.local` is git-ignored.

### 6.3 CI (GitHub Actions, add to `.github/workflows/ci.yml`)

Frontend job: `npm ci` → `npm run gen:api` and `git diff --exit-code src/frontend/src/api/schema.d.ts` (fails if someone changed the spec without regenerating) → `typecheck` → `lint` → `test` → `build`.

Backend job (Alvin): export FastAPI's generated OpenAPI and compare it with `docs/ms2/api/openapi.yaml` using **oasdiff** (`oasdiff breaking`); fail on any breaking difference and on any path or schema the spec has but the API lacks.

### 6.4 Contract changes

`docs/ms2/api/openapi.yaml` changes only through a PR titled `contract: …`, approved by both the frontend owner and Alvin. Additive changes are cheap; renames and removals are not allowed in v1.

---

## 7. How the frontend gets deployed

**Tonight (Mon/Tue night): the API serves it.**
- `src/frontend/Dockerfile` is a build stage: `node:22` → `npm ci` → `npm run build` → `dist/`.
- The API's Dockerfile copies `dist/` from that stage and serves it (FastAPI `StaticFiles`, with every non-`/api` path that is not a file falling back to `index.html` for client-side routes).
- `dist/` is **never committed** to git. `make up` on a laptop keeps working.
- Deploying = merge into `milestone2`, then Linus or Alvin runs `git pull && docker compose build && docker compose up -d` on the App VM.

**From Tue morning: Cloudflare Worker with static assets** (Linus sets this up; the frontend owner writes the two files):
- `wrangler.jsonc`: assets directory `./dist`, single-page-application fallback, and the Worker script runs first only for `/api/*` (check the exact keys against the current Wrangler docs: `assets.directory`, `assets.not_found_handling: "single-page-application"`, `assets.run_worker_first: ["/api/*"]`).
- `worker/index.ts`: forwards `/api/*` to `https://origin.earthgrep.com` with the Cloudflare service token headers (`CF-Access-Client-Id`, `CF-Access-Client-Secret`) from **Worker secrets**, passing through method, body, cookies and `Set-Cookie`.
- Deploy runs in GitHub Actions on merge to `milestone2` with a `CLOUDFLARE_API_TOKEN` repository secret. Nobody deploys from a laptop.
- If this is not working by Tue 14:00, the API keeps serving the files for the demo.

---

## 8. Git workflow

- Branch `ms2/frontend` from `milestone2`. Small PRs into `milestone2`; Linus or Alvin reviews and merges.
- **First PR (tonight, before UI work):** `docs/ms2/api/openapi.yaml` (section 4.9), this brief as `docs/ms2/frontend-contract.md`, the Vite project skeleton, `gen:api`, MSW with the happy-path fixture. Alvin builds against the same spec, so this PR goes first.
- Never commit `dist/`, `node_modules/`, `.env*` (except `.env.example`), screenshots over 1 MB, or data.
- Commit messages: imperative, prefixed with the area (`frontend: …`, `contract: …`).

---

## 9. Definition of done for MS2 (Tue ~16:00 ET)

- [ ] `/`, `/try`, `/app` work on desktop Chrome/Safari/Firefox and a phone width of 360 px.
- [ ] With mocks: every scenario in section 5 renders correctly; the unknown `check` event causes no error.
- [ ] With the real backend (via `npm run dev:real` and then on `app.earthgrep.com`): one query "golf courses in Massachusetts" goes from typing to sites on the map.
- [ ] Types are generated from `openapi.yaml`; CI is green (typecheck, lint, tests, build, schema diff).
- [ ] No secrets in the repo or in `dist/` (search the built JS for "password", "token", "secret").
- [ ] `docs/ms2/frontend.md`: how to run, how mocks work, screenshots of the three screens (for the MS2 slides and the rubric's "app mock-up + working skeleton").
- [ ] He can explain every part in the presentation: the job/event model, polling, the session cookie, why the frontend is static, how it reaches the API.

---

## 10. Out of scope for MS2 (don't build)

User accounts, satellite imagery layers, drawing custom areas on the map, exporting results, sharing links, Server-Sent Events, editing or deleting conversations on the server, i18n, analytics, cookie banners.

---

## 11. Changes, 20 Oct 2026 (the backend agent)

From the backend owner, 20 Oct 2026, 00:43 ET. The backend is now an agent: it searches OSM, Wikidata and the web for
example places, looks at aerial images, runs the similarity search and checks the results with vision. **A query
takes 1–3 minutes**, not a few seconds. Changes to this contract (the event shapes are also in
`docs/ms2/agent-contracts.md`):

1. **Polling:** 500 ms for the first 10 s, then every 2 s, as before, but give up only after **10 minutes** (not 90 s).
   Until then, show the live progress from the events.
2. **New event types** (additive):
   - `tool`: `{name, summary, ms}`, one progress line per step ("Found 37 golf courses in OSM");
   - `seeds`: `{seeds: [{id, name, lon, lat, source, kept, reason, chip_id}]}`, the example places the agent picked
     (`kept`) or rejected, with the reason;
   - `check`: `{site_id, status: confirmed|rejected|uncertain, confidence, reason, chip_id}`, the agent's verdict per
     result.
   Unknown event types are still ignored without errors.
3. **New endpoint:** `GET /api/v1/chips/{chip_id}` returns the aerial image (PNG) the agent looked at. Show it in the
   site details panel and next to seeds and checks.
4. **Results:** sites carry real `verification` (confirmed, rejected or uncertain, with a reason) and
   `details.chip_id`.
5. **Live backend for testing:** https://dev.earthgrep.com (temporary, no Cloudflare login; the shared password gate
   comes from the API). The password comes separately.

Everything else stays as above: `/api/v1`, the session password, jobs and events, similarity is not a confidence.

**`openapi.yaml` 1.1.0-ms2 (proposed by the frontend; needs both owners' approval, 6.4).** The spec gains the schemas
`ToolData`, `Seed`, `SeedsData` and `CheckData` for these events, and `details.chip_id`, so the frontend's types stay
generated from the spec (section 0). `Event.data` becomes an `anyOf`: as a `oneOf` whose last branch accepts any
object, every event matched two branches and no event validated against the spec (section 5's ajv test failed).
The API's contract check (`earthgrep_api.openapi_check`) requires every schema of the contract in the API, so the API
needs pydantic models for the four new schemas before this lands; its rewrite of unions into `oneOf` may need the same
exception for `Event.data`.
