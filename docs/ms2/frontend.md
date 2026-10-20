# Earthgrep frontend (MS2)

The web app in `src/frontend`, built per `docs/ms2/frontend-contract.md` against `docs/ms2/api/openapi.yaml`. It
has three screens: a landing page, a password page and the app, where each question becomes a job whose events show
up in the chat and on the map. The screenshots run on the mock backend, so every site, example and image in them is
made up.

![Landing page](img/frontend-landing.png)

![Password page](img/frontend-try.png)

![The app: the agent's steps, example places and checks in the chat, the sites on the map and in the list, the details of site 3](img/frontend-app.png)

## Run it

```bash
cd src/frontend
npm ci
npm run dev
```

The app is on http://localhost:5173, and the mock backend's password is `dev`. Against the live test backend, sign
in with the shared password:

```bash
EARTHGREP_DEV_BACKEND=https://dev.earthgrep.com npm run dev:real
```

## How a question travels

1. `POST /api/v1/jobs` with the text, the conversation id and a new `client_msg_id` returns a `job_id` at once.
   Sending the same `client_msg_id` again returns the same job, so the app retries a send that did not arrive.
2. The app polls `GET /api/v1/jobs/{job_id}?after={last_seq}` every 500 ms for the first 10 s, then every 2 s, one
   request at a time. After 10 minutes it stops and offers Keep waiting; a tab hidden for a minute stops polling until
   it is visible again.
3. Each answer carries only the new events, and `src/state/events.ts` folds them into the screen: the progress line
   (`status`), the agent's steps (`tool`), how it read the question (`plan`), the example places with the aerial
   images it looked at (`seeds`), its answer (`message`), the sites (`results`, where a later set replaces the earlier
   one), its verdict per site (`check`) and errors. Event types the app does not know are skipped.
4. Conversations stay in this browser's `localStorage`. After a reload, jobs that were still running are polled again
   from where they stopped.

The session is an HttpOnly cookie that the API sets after the shared password, so the app never reads it. An answer
that is not JSON, or a redirect, counts as an ended session: the app goes to `/try`, keeps the typed text and returns
to the same chat after the sign-in.

## Mocks

`npm run dev` starts MSW (Mock Service Worker), which answers `/api/v1` in the browser as the spec says and releases
each job's events over a few seconds. The Mock data badge in the header lists these scenarios:

| The message contains | The mock backend |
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
storage and the client's error handling.

## Deploy

`src/frontend/Dockerfile` builds `dist/` in its `build` stage and serves it with nginx: client-side routes get
`index.html`, and `/api/` goes to the API. `make up` runs that image. For Cloudflare, `wrangler.jsonc` serves `dist/`
and runs `worker/index.ts` only for `/api/*`, which it forwards to the origin with the Access service token from the
Worker's secrets. The CI job `frontend` regenerates the types and fails if `schema.d.ts` is out of date, then runs
the typecheck, lint, tests and build.

## On a phone

At 360 px the map sits on top, the chat and the results list share the lower half, and site details open as a sheet.

![The app at 360 px wide](img/frontend-app-phone.png)
