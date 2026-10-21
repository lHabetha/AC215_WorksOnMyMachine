# Earthgrep frontend (MS2)

The web app in `src/frontend`, built against `docs/ms2/api/openapi.yaml` as `docs/ms2/frontend-contract.md`
describes. It has a password page (at `/` and `/try`) and the app. The app keeps the layout of the earlier prototype:
satellite imagery fills the window, one column on the left holds the question and the places found, and the
selected place opens as a card.

![The app: golf courses in Massachusetts, 311 places beside the satellite map](img/frontend-app-list.jpg)

These are real results from a local test backend that answers the same `/api/v1` contract and labels its places from
OpenStreetMap (it is not in this repo): golf courses in Massachusetts, 310 of the 357 that OpenStreetMap maps there,
and one course it does not have.

![The golf course that is not on the map, selected: its outline on the imagery and its card](img/frontend-app.jpg)

![Password page](img/frontend-try.png)

## Run it

```bash
cd src/frontend
npm ci
npm run dev
```

`npm run dev` serves http://localhost:5173 and passes `/api` to the team's API, https://app.earthgrep.com; sign in
with the shared password. To use another backend, name it:

```bash
EARTHGREP_DEV_BACKEND=http://localhost:9000 npm run dev
```

`npm run dev:mock` runs the app with no backend at all, on the mock backend described below.

## The screen

- The question goes in the search box. The URL keeps it (`/app?q=golf+courses+in+Massachusetts`), so a link runs the
  search and a reload shows it again; past searches are in the menu.
- While the agent works, the column shows each of its steps and the time so far.
- When the places arrive, the column gives a title, one line on what was searched, the agent's notes (its checks on
  aerial images and its own words), downloads as CSV or GeoJSON, and the places, best first. Each has a satellite
  picture, or the aerial image the agent checked when there is one.
- On the map each place is a pin on the imagery, with its outline when zoomed in. When the backend labels places
  from OpenStreetMap, green marks an example the search learned from, white a mapped place it was not shown and red
  one that is not on the map; places without those labels are red. The states a search covers are outlined (not for a
  search of the whole country), from `public/us-states.json`, which `scripts/us_states.py` makes from the Census
  outlines in `src/tools`.
- A place's card has its picture, what the map and the agent say of it, its coordinates, a Yes or No (kept in this
  browser and written into the downloads), links to Google Maps and OpenStreetMap, and every field the backend sent.

## How a question travels

1. `POST /api/v1/jobs` with the text, the conversation id and a new `client_msg_id` returns a `job_id` at once.
   Sending the same `client_msg_id` again returns the same job, so the app retries a send that did not arrive.
2. The app polls `GET /api/v1/jobs/{job_id}?after={last_seq}` every 500 ms for the first 10 s, then every 2 s, one
   request at a time. After 10 minutes it stops and offers Keep waiting; a tab hidden for a minute stops polling until
   it is visible again.
3. Each answer carries only the new events, and `src/state/events.ts` folds them together: the phase (`status`), the
   agent's steps (`tool`), how it read the question (`plan`), the example places it looked at (`seeds`), its words
   (`message`), the places (`results`, where a later set replaces the earlier one), its verdict per place (`check`)
   and errors. Event types the app does not know are skipped.
4. Searches stay in this browser's `localStorage`; after a reload, jobs that were still running are polled again from
   where they stopped. Result sets can be large, so only a conversation's last four searches are stored with their
   places; older ones are fetched again when shown (the API keeps a job for 24 hours).

The session is an HttpOnly cookie that the API sets after the shared password, so the app never reads it. An answer
that is not JSON, or a redirect, counts as an ended session: the app goes to `/try`, keeps the typed question and
returns to the same page after the sign-in.

What the map says of a place comes from the backend in `details` (`osm`: `example`, `mapped` or `new`, with `name`
and `osm_ref`). The team's agent does not send these yet, so its places show without those labels, with the agent's
own verdict from its `check` events instead. When a question names no kind the backend knows (`concept_unknown`),
the app offers up to 16 kinds from the error's list.

The agent's `tool`, `seeds` and `check` events are typed in the app (`src/api/client.ts`) from
`docs/ms2/agent-contracts.md`, because `openapi.yaml` 1.0.0 types their data as any object.

## Mocks

`npm run dev:mock` starts MSW (Mock Service Worker), which answers `/api/v1` in the browser as the spec says and
releases each job's events over a few seconds. Its places and pictures are made up, and the header says so. The
Mock data menu lists the scenarios:

| The question contains | The mock backend |
|---|---|
| none of the words below | runs a normal job: steps, 10 examples (2 set aside), 24 sites, 8 checks, a refined result set, an answer, and an event type the app has to ignore |
| "whole US", "USA" | searches all 49 regions, about twice as slowly, with a system message on the way |
| "nothing", "nowhere" | finds no sites |
| "volcano" | fails with `concept_unknown`; the app offers the known concepts |
| "Hawaii", "Alaska" | fails with `region_unknown` |
| "spam" | refuses the job with `429` and a 20 s wait |
| "down" | refuses the job with `503`, search starting up |

The same menu ends the session: the next request gets an HTML page instead of JSON. A production build contains no
mock code.

`npm test` validates every fixture, and every job and refusal the scenarios produce, against `openapi.yaml` (each
event against the schema of its type). It also runs the polling on a fake clock and covers the event folding, the
places and their labels, the downloads, the storage and the client's error handling.

## Deploy

The API image (`src/api/Dockerfile`, stage `web`) builds the app from `src/frontend` and the API serves `dist/` at
`/`, which is how https://app.earthgrep.com serves it. `src/frontend/Dockerfile` builds the same `dist/` and serves it
with nginx for `make up` (:3000): client-side routes get `index.html`, `/api/v1/` goes to the API as it is, and other
`/api/` paths lose the prefix (`/api/health`, as the smoke test uses). For Cloudflare, `wrangler.jsonc` serves `dist/`
and runs `worker/index.ts` only for `/api/*`, which it forwards to the origin with the Access service token from the
Worker's secrets. The CI job `frontend` regenerates the types and fails if `schema.d.ts` is out of date, then runs
the typecheck, lint, tests and build.

The satellite imagery is Esri World Imagery, credited on the map and in the column.

## On a phone

At 390 px the map sits on top and the column scrolls below it; a place's card opens as a sheet.

![The app at 390 px wide](img/frontend-app-phone.jpg)
