# MS4 screenshots: the web app end to end on the local stack

Taken on 2 Dec 2026 from `make up-v2` on one machine (Chromium, 1440 × 900, desktop). The browser talks to the API at
`localhost:9000`, the API queues the job in Redis, the agent worker runs it and the web app polls the events. The
stack uses the scripted v2 agent with fake search and fake photo checks (`infra/compose/laptop-v2.yml`), so the
places are random points and each verdict reads "fake verdict sure_yes". The map photos are real (Esri World
Imagery). The same flow is the Playwright test `src/frontend/e2e/app2.e2e.ts` (`make e2e-web`).

| File | Step |
|---|---|
| [`01-sign-up.jpg`](01-sign-up.jpg) | sign up with an email and a password |
| [`02-empty-chat.jpg`](02-empty-chat.jpg) | the empty state: example questions and a map |
| [`03-working.jpg`](03-working.jpg) | the agent at work: a status word in the chat, the search area on the map, a Stop button |
| [`04-results.jpg`](04-results.jpg) | the answer: places on the map coloured by the check, the summary card, the result list, CSV and JSON export |
| [`05-one-place.jpg`](05-one-place.jpg) | one place: the photo the check used, the verdict, size, scores, a Google Maps link |

The same app with real data on dev.earthgrep.com: [`../../ms5/screenshots/dev-estonia-solar.jpg`](../../ms5/screenshots/dev-estonia-solar.jpg)
(solar farms in Estonia) and [`../../ms5/screenshots/dev-lithuania-change.jpg`](../../ms5/screenshots/dev-lithuania-change.jpg)
(a change search in Lithuania).

![The answer on the local stack](04-results.jpg)
