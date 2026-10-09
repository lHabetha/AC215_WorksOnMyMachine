# frontend

**Milestone:** MS2 (static page), MS4 (full UI)

Plain MapLibre GL page, no build step (`docs/decisions.md` D7). Click the map to add seed places, choose a year, search; results are drawn as points with Google Maps links. nginx serves `site/` and passes `/api/` through to the `api` service, so the browser makes same-origin requests only.

## Run

```bash
make up          # http://localhost:3000
```

For quick edits without Docker, serve `site/` with any static server and run the API on :9000. `/api` then needs a proxy, or change `API` in `app.js` while testing.

## Attribution

The footer carries the required AEF (CC-BY 4.0), Esri imagery and OSM (ODbL) attributions; keep them on every view that shows data.
