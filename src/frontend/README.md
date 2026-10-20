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

That serves http://localhost:5173 with the mock backend; its password is `dev`. To use a real backend, point the
dev server's `/api` proxy at it and sign in with the shared password:

```bash
EARTHGREP_DEV_BACKEND=https://dev.earthgrep.com npm run dev:real
```

`make up` builds the image and serves the app on http://localhost:3000 next to the API.

| Script              | Does                                                             |
| ------------------- | ---------------------------------------------------------------- |
| `npm run dev`       | dev server with the mock backend                                 |
| `npm run dev:real`  | dev server, `/api` proxied to `EARTHGREP_DEV_BACKEND`            |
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
- `src/state/`: conversations in `localStorage`, and a job's events folded into what the screens show.
- `src/pages/` and `src/components/`: the landing page, the password page and the app (chat, map, results, site
  details).
- `src/mocks/`: the mock backend (MSW) and its fixtures. It runs only in `npm run dev`; builds leave it out.
- `Dockerfile`: stage `build` makes `dist/`, the last stage serves it with nginx (`nginx.conf`).
- `wrangler.jsonc` and `worker/index.ts`: the Cloudflare Worker that serves `dist/` and forwards `/api/*` to the
  origin.

## Attribution

The map credits AlphaEarth (CC-BY 4.0), OpenStreetMap (ODbL) and OpenFreeMap through its attribution control; keep
it on every view that shows data.
