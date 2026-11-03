# Tools library (`src/tools`, package `earthgrep_tools`)

Written 20 Oct 2026 for the agent MVP. Contract: "Tools library" in the agent contracts
(`earthgrep-agent-mvp-contracts.md`, to be copied to `docs/ms2/agent-contracts.md`). Deviations from it are listed
at the end. All latencies below were measured on 20 Oct 2026, 01:00–02:30 ET, from a laptop in Cambridge, MA
(IPv4); the App VMs in `us-central1` will see similar or lower numbers.

```python
from earthgrep_tools import osm_find, geocode, wikidata_search, wikidata_sparql, imagery_chip, regions, ToolError

res = await osm_find(["leisure=golf_course"], region="US-MA", limit=20)
event_line = res.summary()  # "Found 360 OSM places in US-MA, returned 20 (random sample): 20 outlines, 0 points"
chip = await imagery_chip(res.places[0].lon, res.places[0].lat, size_m=800)
if chip.ok:
    png = chip.png_bytes  # also served later by chip_id: await get_chip_png(chip.chip_id)
```

## Common behaviour

| | |
|---|---|
| Interface | `async` functions, pydantic results (`earthgrep_tools.models`). Each takes an optional `ctx: ToolContext`; without one, a context per event loop is built from the environment. |
| Errors | `ToolError(service, message, status)`. The message is written for the agent: pass it on as the tool result. "No result" is not an error (`geocode` → `None`, a chip without imagery → `chip.ok == False` with `chip.reason`). |
| User-Agent | `earthgrep/0.1 (linus@earthgrep.com)` on every request (Nominatim, Wikimedia and overpass-api.de require one; overpass-api.de answers 406 without). |
| Retries | 429, 500, 502, 503, 504, timeouts and connection errors: up to 4 attempts, backoff 2 s × 2ⁿ with jitter, `Retry-After` honoured. Other 4xx fail at once. |
| Cache | Redis (`REDIS_URL`, the stack's Redis on `eg-core`) for 24 h, keys `tools:<kind>:<hash>`. Without `REDIS_URL`, or while Redis fails, an in-process LRU (256 MB) takes over and Redis is retried after 30 s: the tools keep working, only unshared. |
| Rate limits | Nominatim 1 request/s and Overpass 1 request/s, as a Redis slot (`tools:rl:<service>`, `SET NX PX`) shared by every worker; per-process concurrency: Overpass 2, Wikidata SPARQL 2, Planetary Computer 4. |
| Logs | one JSON line per HTTP call (`earthgrep.runlog`, component `tools`): service, status, ms; retries as warnings. |

Settings (`ToolSettings`, env prefix `EARTHGREP_TOOLS_`): `REDIS_URL` (or `EARTHGREP_TOOLS_REDIS_URL`),
`CACHE_TTL_S` (86400), `IPV4_ONLY` (set it on laptops whose IPv6 route is black-holed, as on the team's network:
every service here then hangs ~60 s per connection), `OVERPASS_URLS`, `OVERPASS_HEDGE_S` (10),
`OVERPASS_MAX_CHUNKS` (3), `OVERPASS_BUDGET_S` (90), `NOMINATIM_URL`, `WIKIDATA_MAX_ROWS` (500), `PC_DATA_URL`,
`NAIP_SINCE` (2018-01-01), `MAX_ATTEMPTS`, `BACKOFF_S`; imagery: `EARTHGREP_IMAGERY_BACKEND` (`direct` | `pc_tiler`),
`NAIP_INDEX_URI`, `NAIP_INDEX_PATH`, `NAIP_SAS` (`auto`), `NAIP_READ_THREADS` (16), `NAIP_TIMEOUT_S` (30); see
[`imagery.md`](imagery.md).

## `osm_find(tags, region=None, bbox=None, limit=50)` → `OsmFindResult`

OSM features matching **any** of the tag filters, inside a state (`region="US-MA"`, also `"MA"` or
`"Massachusetts"`), a `bbox=[west, south, east, north]`, or (neither) all of CONUS.

- **Tag filters** (one string each): `leisure=golf_course`; `leisure` or `leisure=*` (any value);
  `sport=golf|tennis` (one of); `name~Airport` (regex); `k!=v`, `k!~re`; conditions that must all hold are joined by
  commas: `power=plant,plant:source=solar`. Keys are validated, values escaped (no QL injection).
- **Result:** `places` (≤ `limit`, max 500), `total` (matches in the scanned area), `sampled`, `complete`, `filters`,
  `area`, `endpoint`, `notes`, `ms`, `attribution`, `summary()`. Each `Place`: `osm_id` (`"way/29871905"`),
  `osm_type`, `name`, `tags`, `lon`/`lat` (centre of the bbox, as Overpass `out center`), `kind`
  (`polygon` | `line` | `point`; `point` = an OSM node, flagged so the agent can avoid it), `geometry` (GeoJSON
  Polygon/MultiPolygon simplified to ≤ 200 vertices, holes kept), `area_m2` (geodesic, of the full-resolution
  outline), `region` (state of the centre).
- **Sampling:** when more than `limit` match, a random sample seeded by the query (the same call returns the same
  places), ways/relations first, nodes only to fill up.
- **Region:** queried by the state's bbox and filtered to the state outline locally, with the same Census outlines
  the index shards use, so a place's `region` is the shard it is in.
- **One query per area:** `out count; out geom qt 1500;`. Asking for outlines costs no extra time (MA golf
  courses: 20 s centres only, 21 s with all 360 outlines, 4.2 MB), so outlines come in the same round trip. When
  more than 1,500 match, it falls back to centres of everything (`out tags center`) + outlines of the sample only.
- **Servers:** `overpass-api.de` first, `maps.mail.ru` and `overpass.private.coffee` as mirrors. If the primary has
  not answered after 10 s, the next mirror is raced against it (first answer wins); 429/5xx/timeouts and Overpass
  `runtime error` remarks move on to the next mirror; a 400 (bad query) fails at once.
- **CONUS:** a single CONUS-wide query does not finish (golf courses: no answer within 180 s), so the area is split
  into 5° boxes that touch a state; 3 random boxes are scanned in parallel, within a 90 s budget; `complete` is
  then `False` and `notes` says so. Pass a state whenever the plan allows.

| Measured (uncached, limit 20) | Latency |
|---|---|
| golf courses, US-MA (360 found), 3 runs | 41, 41, 44 s; the answering server itself took 20–34 s, the rest was waiting for the slow primary before the hedge |
| golf US-CO (269), aerodromes US-NE (248), quarries US-VT (335), solar plants US-NC (812) | 41, 32, 39, 38 s; median 38 s |
| aerodromes, CONUS, 6 boxes, no budget (before the fix) | 297 s, 2,854 found |
| aerodromes / golf courses, CONUS, 3 boxes, 90 s budget | 65 s (1,089 found) / 75 s (738 found), 20 returned from 4–8 states |
| the same call again (cache) | 0.02 s |

The public Overpass servers were the bottleneck all night: 504s, 429s and 20–45 s per state query, while the same
queries took ~1 s per 1×2° box on 24 Sep 2026. The cache hides this for repeated queries; for the next milestone a
self-hosted Overpass or a Geofabrik-extract index (CLAUDE.md: bulk OSM goes through Geofabrik + osmium) would make
this a sub-second call.

**PostGIS backend (added later on 20 Oct 2026, [geo.md](geo.md)).** `EARTHGREP_OSM_BACKEND=postgis` with
`EARTHGREP_OSM_DSN` makes `osm_find` answer from the Geo VM's database (all of US OSM, imported from Geofabrik):
same inputs and result, `result.backend == "postgis"`, CONUS in one query (`complete=True`). If the database is
unreachable it falls back to Overpass and says so (`result.fallback`, `summary()`). The default stays `overpass`
until `infra/gcp/connect-geo.sh` switches the App VMs.

**Terms:** OSM data is ODbL: show "© OpenStreetMap contributors" wherever places are shown (`attribution` field).
Overpass API usage policy (overpass-api.de): fair use, about 10,000 queries and 1 GB per day per user, two
concurrent queries per IP; we send at most 2, 1/s, and cache 24 h.

## `geocode(text, country="us")` → `GeocodeResult | None`

Nominatim `/search` (`format=jsonv2, addressdetails=1, limit=1, countrycodes=us`). Result: `name`,
`display_name`, `lon`, `lat`, `bbox` (west, south, east, north; Nominatim's own order is south, north, west, east),
`region_id` (from Nominatim's `ISO3166-2-lvl4`, e.g. `US-MA`, else the state outline containing the point),
`osm_id`, `category` (e.g. `boundary/administrative`), `attribution`. `None` when nothing matches.

| Measured | Latency |
|---|---|
| 5 places, uncached | median 0.91 s (min 0.43, max 1.09), including the 1 request/s slot |

**Terms:** [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/): at most 1 request/s
for the whole application (enforced across workers through Redis), an identifying User-Agent, cache results, no
bulk geocoding, no autocomplete. One geocode per agent plan is well within it.

## `wikidata_search(text, limit=10)` and `wikidata_sparql(query)` → `WikidataResult`

- `wikidata_search`: `wbsearchentities` on www.wikidata.org (English labels and aliases), then one SPARQL query for
  the hits' P625 coordinates. Items: `qid`, `label`, `description`, `lon`, `lat`, `url`.
- `wikidata_sparql`: any SELECT on query.wikidata.org. A `LIMIT 501` is appended when the query has none; more
  than 500 rows → `truncated=True`. Per row: `qid` (first entity URI), `label` (first `…Label` variable), `lon`/`lat`
  (first WKT `Point(lon lat)` value; points on other globes are skipped), `values` (every variable as a string).
  At most 2 attempts: a query that hit the service's 60 s limit hits it again, so the error tells the agent to drop
  transitive paths (`P131*`, `P279*`) or add a LIMIT. Example that answers in ~0.6 s:

  ```sparql
  SELECT ?item ?itemLabel ?coord WHERE { ?item wdt:P31 wd:Q1048525; wdt:P17 wd:Q30; wdt:P625 ?coord.
    SERVICE wikibase:label { bd:serviceParam wikibase:language "en". } } LIMIT 200
  ```

| Measured | Latency |
|---|---|
| `wikidata_search`, 5 terms | median 0.21 s (0.16–0.33) |
| `wikidata_sparql`, 3 class queries, 200 rows each | median 0.62 s (0.52–3.5) |
| golf courses with `wdt:P131* wd:Q771` (in MA, transitive) | > 60 s: server timeout |

**Terms:** Wikidata content is CC0. Wikimedia's User-Agent policy and the query service's limits (5 parallel
queries per client, 60 s of query time per minute) are respected: 2 parallel, results cached 24 h.

## `imagery_chip(lon, lat, size_m=400, px=512)` → `Chip`

> **Since 20 Oct 2026 the default backend reads the NAIP COGs directly** (`EARTHGREP_IMAGERY_BACKEND=direct`,
> `earthgrep_tools/naip.py`): no per-IP rate limit, ~4.5 chips/s per App VM. Method, measurements and the before/after
> evaluation are in [`imagery.md`](imagery.md). The Planetary Computer data API method described below is the
> `pc_tiler` backend and the automatic fallback when the footprint index cannot be loaded.

A north-up RGB PNG, `size_m` × `size_m` on the ground (200–2,000 m), `px` × `px` (64–1,024), from NAIP
(USDA Farm Service Agency, 0.3–1 m aerial imagery of the contiguous US, public domain) via the Microsoft Planetary
Computer data API. Fields: `chip_id` (hash of lon/lat/size/px and the mosaic search; 24 chars), `png_bytes`,
`captured` (acquisition date of the main image), `native_gsd_m` (0.3/0.6/1.0), `gsd_m` (= size_m / px), `items`
(NAIP item ids used), `coverage` (share of pixels with imagery), `source` (`naip`), `attribution`, `ok`.
No coverage (outside CONUS, water beyond the NAIP footprint, Alaska): `png_bytes=None`, `reason` set; no other
provider is tried. `get_chip(chip_id)` / `get_chip_png(chip_id)` return a chip made in the last 24 h by any worker
(Redis), for `GET /api/v1/chips/{chip_id}`.

### How the chip is made (and why)

The atlas run on 17 Oct was throttled by one STAC `/search` per site. Three methods were measured tonight (10
points across CONUS, 512 px):

| Method | Requests per chip | 400 m chip | 2 km chip |
|---|---|---|---|
| A. item lookup + direct COG read with a SAS token (atlas method; rasterio, 5 points) | 1 lookup + many range reads | 1.2–10 s | 15–75 s |
| B. registered mosaic + XYZ tiles stitched (not built) | 1 lookup + 4–16 tiles | 1.4 s per tile measured; 4–9 tiles [calc] | 9–16 tiles [calc] |
| **C. registered mosaic + point lookup + server-side crop (chosen)** | **1 lookup (0.16 s) + 1 crop (~0.9 s)** | **median 1.08 s** | **median 1.28 s** |

Method C:
1. Register one mosaic search once: `POST /api/data/v1/mosaic/register` with collection `naip`,
   `datetime >= 2018-01-01`, sorted newest first. The id is a hash of the search (stable across restarts); it is
   cached 24 h and re-registered on a 404.
2. `GET /mosaic/{search_id}/point/{lon},{lat}/assets` (until Nov 2026 `/mosaic/{search_id}/{lon},{lat}/assets`) lists the NAIP items over the centre, newest first. This uses the
   registered search, not the STAC API, and was never throttled tonight.
3. `GET /item/bbox/{minx},{miny},{maxx},{maxy}/{px}x{px}.png?collection=naip&item=…&assets=image&asset_bidx=image|1,2,3&coord_crs=EPSG:3857&dst_crs=EPSG:3857`
   crops the newest item that holds the whole chip, server-side, in Web Mercator (a square there is a square on the
   ground). The NAIP blobs are in Azure West Europe; this way only the PNG crosses the Atlantic.
4. NAIP items are ~6 × 7 km quarter quads. A chip that runs off its item comes back partly transparent; the items
   at the chip's corners (same campaign year first) are then cropped and pasted into the holes. Checked by eye on a
   2 km chip at a quarter-quad corner in Charlestown, Boston (4 items, 2023, no visible seam).

No SAS token is needed for this (the data API reads the blobs itself), so no token is ever handed out (the PC terms
make tokens non-transferable).

| Measured (uncached, 512 px, random CONUS points) | Latency |
|---|---|
| 400 m, 10 chips one after another | median 1.08 s (0.14–3.41); 9 with imagery, 1 at sea; 1 needed more than one item |
| 2 km, 10 chips one after another | median 1.28 s (0.14–2.64); 7 with imagery, 3 at sea / in Mexico; 3 needed several items |
| 1 km, 10 chips at once (4 in flight) | 5.8 s for all 10 |
| the same chip again (cache) | 0.001 s |
| "golf courses in Massachusetts" demo chips (1.2–1.5 km) | 1.0–3.3 s |

PNG size: 0.3–0.7 MB at 512 px (24 h in Redis). An agent job with 150 chips puts ~75 MB in Redis for a day.

**Terms:** NAIP is public domain (USDA FSA); the attribution string credits USDA FSA and Microsoft Planetary
Computer. The Planetary Computer data API is free and anonymous; its Supplemental Terms of Use (previews) allow
rate limiting outside Azure West Europe and make tokens non-transferable; nothing forbids this use. Rate: at most 4
requests in flight per worker.

## `regions(searchable_only=False)` → `list[Region]`

US Census 2024 cartographic boundary file `cb_2024_us_state_5m` (public domain), the same file the cluster index is
sharded by. 56 regions (50 states, DC, PR, 4 territories), each `id` (`US-MA`), `name`, `bbox` (from the full
outline), `searchable` (True for the 48 contiguous states + DC = the 49 index shards). Synchronous: the data ships
in the package (`data/states_2024.geojson.gz`, 239 kB, outlines simplified to 0.002° ≈ 200 m). Also:
`get_region("MA" | "US-MA" | "Massachusetts")` and `region_of(lon, lat)` (point in state; coastal water and
everything abroad → `None`, as `US-NONE` in the index). Rebuild: `python -m earthgrep_tools build-regions <zip>`.

## Tests and demo

- `uv run pytest src/tools`: 65 offline tests. Answers of the real services were recorded on 20 Oct 2026 by
  `src/tools/tests/record_fixtures.py` into `tests/fixtures/*.json.gz` (RI golf courses, 3 geocodes, Wikidata
  search + SPARQL, 3 chips at 64 px including the 4-item corner and Anchorage) and replayed through an
  `httpx` transport; retries, mirror fallback, hedging, the CONUS budget, Redis fallback and the 1 request/s slot
  are tested with mock transports. Coverage of the package: 90 %.
- `uv run pytest -m network src/tools`: one live call per tool (4 tests, ~30 s).
- Redis path checked by hand against a `redis:7-alpine` container: a second context read the chip from Redis in
  3 ms, `get_chip_png` returned the same bytes, and three parallel Nominatim slots took 2.0 s.
- `uv run python -m earthgrep_tools demo "golf courses in Massachusetts"`: prints 10 places and writes 3 chips to a
  temp folder. Output of a run on 20 Oct 2026 in `docs/ms2/logs/tools-demo.txt`.

## Deviations from the contract

1. `osm_find` returns `OsmFindResult` (places plus `total`, `sampled`, `complete`, `notes`, `summary()`), not a
   bare list, so the agent can say "Found 37 …" and knows when a list is partial. `Place.osm_id` is `"way/123"`
   (OSM ids are unique per type only), and `Place` has `kind` and `region`.
2. `imagery_chip` with no imagery returns a `Chip` with `png_bytes=None` and `reason`, not `None`, so the reason
   reaches the agent. `size_m` outside 200–2,000 is a `ToolError`. Extra fields: `native_gsd_m`, `items`,
   `coverage`, `size_m`, `px`, `lon`, `lat`. Extra functions `get_chip`, `get_chip_png` for the chip endpoint.
3. `regions()` is synchronous (packaged data, no I/O) and returns all 56 Census regions with a `searchable` flag.
4. `geocode` has a `country` parameter (default `"us"`) and returns `None` for no match; `wikidata_*` return
   `WikidataResult`.
5. Added for operations: `EARTHGREP_TOOLS_IPV4_ONLY`, and the CONUS chunking/budget above.
