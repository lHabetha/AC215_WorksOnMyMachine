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

That serves http://localhost:5173 and passes `/api` to the team's test backend, https://dev.earthgrep.com; sign in
with the shared password. Another backend, such as the local stack's API, is named like this:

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

## Layout

- `src/api/`: `schema.d.ts` (generated, never edited by hand), `client.ts` (every call; an answer that is not JSON,
  or a redirect, means the session ended), `jobs.ts` (sending a message and polling its events, the only module that
  knows about polling).
- `src/state/`: searches in `localStorage`, a job's events folded together, the places of a result set with their
  labels, and the user's Yes or No.
- `src/pages/` and `src/components/`: the landing page, the password page and the app, laid out as the prototype
  was: the satellite map (`MapView`), the search column (`SearchColumn`) and the selected place (`PlaceCard`).
- `src/mocks/`: the mock backend (MSW) and its fixtures. It runs only in `npm run dev:mock`; builds leave it out.
- `Dockerfile`: stage `build` makes `dist/`, the last stage serves it with nginx (`nginx.conf`).
- `wrangler.jsonc` and `worker/index.ts`: the Cloudflare Worker that serves `dist/` and forwards `/api/*` to the
  origin.

## Attribution

The column and the map credit AlphaEarth (CC-BY 4.0), Esri World Imagery and OpenStreetMap (ODbL); keep the credits
on every view that shows data.
