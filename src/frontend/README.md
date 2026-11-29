# frontend

**Milestone:** MS2 (app), MS4 (full UI)

The Earthgrep web app: a static single-page app (Vite, React, TypeScript, MapLibre GL, Tailwind) that reaches the
API only through `/api/v1` on its own origin. The contract is `docs/ms2/api/openapi.yaml`, explained in
`docs/ms2/frontend-contract.md`; `docs/ms2/frontend.md` shows the screens and how a question travels.

## Run

Node 22 or later.

```bash
npm ci
npm run dev
```

That serves http://localhost:5173 and passes `/api` to the team's API, https://app.earthgrep.com; sign in with
the shared password. Another backend, such as the local stack's API, is named like this:

```bash
EARTHGREP_DEV_BACKEND=http://localhost:9000 npm run dev
```

`npm run dev:mock` runs the app on the mock backend instead, with no backend at all; its password is `dev`.

`make up` builds the image and serves the app on http://localhost:3000 next to the API.

| Script              | Does                                                             |
| ------------------- | ---------------------------------------------------------------- |
| `npm run dev`       | dev server, `/api` passed to a real backend                      |
| `npm run dev:mock`  | dev server with the mock backend                                 |
| `npm run gen:api`   | regenerates `src/api/schema.d.ts` from the spec                  |
| `npm run typecheck` | `tsc --noEmit`                                                   |
| `npm run lint`      | ESLint and Prettier                                              |
| `npm test`          | Vitest                                                           |
| `npm run build`     | checks that the types match the spec, typechecks, writes `dist/` |

Only `VITE_USE_MOCKS` and `VITE_APP_VERSION` may be `VITE_` variables: Vite copies those into the browser bundle.
`EARTHGREP_DEV_BACKEND` is read by `vite.config.ts` in Node and never shipped.

## Assessor mode

`/assessor` is the second mode of the app (Search is the first): a town assessor compares the spring 2023 and spring
2025 aerial photos of a property. The code is in `src/assessor/`, its API is `docs/assessor/CONTRACT.md`
(`/api/v1/assessor`, typed by hand in `src/assessor/api.ts`). `npm run dev:mock` serves it with invented sample
properties and painted sample pictures (`src/mocks/assessor/`). To try a case, set
`sessionStorage["eg.mock.assessor"]` to `empty`, `one`, `many` (5,000 changes), `offline`, `error`, `norelease`,
`slow` or `photofail` in the browser's console and reload.

## Layout

- `src/api/`: `schema.d.ts` (generated, never edited by hand), `client.ts` (every call; an answer that is not JSON,
  or a redirect, means the session ended), `jobs.ts` (sending a message and polling its events, the only module that
  knows about polling).
- `src/state/`: searches in `localStorage`, a job's events folded together, the places of a result set with their
  labels, and the user's Yes or No.
- `src/pages/` and `src/components/`: the password page (`/` and `/try`) and the app, laid out as the prototype
  was: the satellite map (`MapView`), the search column (`SearchColumn`) and the selected place (`PlaceCard`).
- `src/mocks/`: the mock backend (MSW) and its fixtures. It runs only in `npm run dev:mock`; builds leave it out.
- `Dockerfile`: stage `build` makes `dist/`, the last stage serves it with nginx (`nginx.conf`).
- `wrangler.jsonc` and `worker/index.ts`: the Cloudflare Worker that serves `dist/` and forwards `/api/*` to the
  origin.

## Attribution

The column and the map credit AlphaEarth (CC-BY 4.0), Esri World Imagery and OpenStreetMap (ODbL); keep the credits
on every view that shows data. The /app2 map's year slider (`src/app2/YearSlider.tsx`, `src/lib/wayback.ts`) shows
older years from Esri World Imagery Wayback (credited per release) or, where Esri has no photo within a year of the
chosen one, the EOX Sentinel-2 cloudless mosaic of that year (credited "EOX IT Services GmbH, contains modified
Copernicus Sentinel data", CC BY-NC-SA 4.0). In `dev:mock`, a message naming years tries it: "golf courses in
Massachusetts in 2019" (an older-year round), "... built between 2018 and 2024" (a change round).

For an older-year or change round the map fetches the slider's years ahead around the top results
(`src/app2/imageryPrefetch.ts`): for the first 20 listed places, and any place picked or hovered, it chooses each
year's imagery at the place's own point and zoom (the key the slider's lookup uses on a picked place) and fetches the
3 x 3 tiles around it once, so switching years on a result paints at once. It stays polite to Esri: at most 4
requests at a time, only the shown round, aborted when another round or chat is shown, nothing fetched twice, nothing
stored beyond the browser's HTTP cache.
