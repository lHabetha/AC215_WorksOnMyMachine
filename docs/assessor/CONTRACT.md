# Assessor mode: data and API contract

One page that the pipeline (`experiments/ma-assessor`), the API (`src/api/earthgrep_api/assessor.py`) and the UI
(`src/frontend/src/assessor`) share. Change it here first.

## Words

- **Flight**: `before` = spring 2023, `after` = spring 2025. MassGIS's photo index has no flight day, so no day is shown.
- **Property**: one tax parcel, id = MassGIS `LOC_ID` (`F_977391_2719529`). A parcel can have several assessor records
  (condominiums): the values shown are the sums, with the number of records.
- **Finding**: one visible change on one property. **Result**: the verdict for a property.
- **Never** in any file, table, response, log or prompt: owner names or owner addresses. They are never read.

`kind` of a finding (clients must accept unknown values and show `label`):

| kind | Label | Meaning |
|---|---|---|
| `new_building` | New building | a main building on a lot that had none, or a full rebuild |
| `addition` | Addition | the footprint of an existing building grew |
| `outbuilding` | Garage or outbuilding | a new garage, barn, shed, cottage, pool house |
| `pool` | Pool | a new pool, in-ground or above-ground (`label` says which when visible) |
| `deck` | Deck, porch or patio | new or bigger deck, porch, veranda, patio |
| `solar` | Solar panels | new panels on a roof or the ground |
| `paving` | Driveway or paving | a clearly new or bigger paved area |
| `dock` | Dock or pier | new or longer |
| `demolition` | Building removed | a building is gone (can lower the value) |
| `site_work` | Construction under way | cleared ground or a foundation, the building is not there yet |
| `other` | Other change | anything else visible that can change the value |

`status` of a result: `changed` (at least one likely finding), `unsure` (only possible findings: shown, ranked lower,
marked), `none` ("No visible change."), `not_checked` (no photo in one flight, or no check has run: never shown as
"no change").

`level` of a finding: `likely`, `possible`. `confidence` is 0 to 1, calibrated on the evaluation set. Words for people:
`High` / `Medium` / `Low`.

## Release (read only, versioned, never overwritten)

`s3://earthgrep-data-094028239533-usw2/massgis/assessor/<release>/`:
`assessor.sqlite` (tables below), `photos-*.pack` (JPEGs back to back, read by byte range), `manifest.json` (file
names, sizes, SHA-256; the API checks the SQLite file before it serves it). With `"photos_folder": "photos-v1"` in the
manifest, the packs are not in the release but in `massgis/assessor/photos-v1/`, which all releases share (all pictures
of the Cape are about 52 GB, and nothing in S3 is ever deleted).

```sql
meta(key TEXT PRIMARY KEY, value TEXT)          -- JSON values: release, before_year, after_year, method, built_at
town(id INTEGER PRIMARY KEY, name, fy INTEGER, parcels INTEGER, checked INTEGER, changed INTEGER, unsure INTEGER,
     min_lon, min_lat, max_lon, max_lat)
parcel(id TEXT PRIMARY KEY, town_id, town, village, address, lon, lat, min_lon, min_lat, max_lon, max_lat,
       area_sqft, geometry,                     -- GeoJSON, WGS84
       use_code, use_desc, fy, year_built, bld_area, res_area, stories, style, units,
       bldg_val, land_val, other_val, total_val, records INTEGER)
address(parcel_id, number INTEGER, number_text, street, street_key, street_core, place_key, unit, display)
photo(parcel_id, view INTEGER, label, west, south, east, north,   -- EPSG:6348 metres of the picture
      px INTEGER, m_per_px, outline,            -- outline: parcel rings in picture fractions [[[x,y],...],...]; 0..1 is
                                                -- inside the picture, a large lot's line runs on outside it: clip it
      before_pack, before_off, before_len, after_pack, after_off, after_len, shift_m)
result(parcel_id TEXT PRIMARY KEY, status, summary, confidence, score, area_sqft, kinds, n_findings, method)
finding(id TEXT PRIMARY KEY, parcel_id, kind, label, level, summary, confidence,
        area_sqft, area_low, area_high,         -- NULL when it cannot be measured
        lon, lat, view INTEGER, shape,          -- shape: polygon in picture fractions 0..1, or NULL
        record_check, record_text)
```

`record_check` compares a finding with the assessor's record: `maybe_recorded`, `maybe_missing`, `unknown`.
The public record has no list of pools, decks or sheds, only totals (`OTHER_VAL`, `BLD_AREA`, `YEAR_BUILT`), and each
town's record year (`fy`) differs. So the words stay careful, and the year is always shown.

## API (all under `/api/v1/assessor`, signed-in users only)

- `GET /meta` -> `{release, before: {year, label}, after: {year, label}, attribution, towns: [{id, name, fy, parcels,
  checked, changed, unsure, bbox, villages: [..]}], kinds: [{kind, label, count}]}`
- `GET /suggest?q=&limit=8` -> `{items: [{id, address, village, town, lon, lat, match}]}`; `match` = `exact`, `close`
  (another spelling or place) or `nearby` (same street, nearest numbers). Never empty when the street exists.
- `GET /properties/{id}` -> `Property` (below)
- `GET /at?lon=&lat=` -> `{items: [{id, address, ...}]}`, the parcel under a map click
- `GET /photos/{id}/{view}/{before|after}` -> JPEG (`Cache-Control: private, max-age=31536000, immutable`; the URL
  carries `?r=<release>`)
- `GET /search?q=` -> an area question in words: `{query: Filters, words: "Pools in Hyannis", understood: true, ...List}`
- `GET /changes?kinds=&town_id=&village=&min_area=&max_area=&level=&review=&sort=&bbox=&limit=&offset=` -> `List`
  (`sort` = `best` (likely first, then confidence and size), `size`, `address`)
- `GET /changes.geojson?...same filters` -> all matching points for the map
- `GET /changes.csv?...same filters` -> the same list as a file (addresses, findings, record values, the user's review)
- `PUT /properties/{id}/review` `{status: "confirmed" | "dismissed" | "follow_up" | null, note}` -> `Review`
- `POST /properties/{id}/ai-check` -> `AiCheck` (a live AI quick check of the property's photos; see "AI check" below)
  (kept per account in Postgres, across releases)

```ts
type Filters = { kinds: string[]; town_id: number | null; village: string | null; min_area: number | null;
                 max_area: number | null; level: "likely" | null; review: string | null;
                 sort: "best" | "size" | "address" };
type List = { total: number; likely: number; items: Card[]; next_offset: number | null;
              coverage?: { checked: number; spot_checked?: number; parcels: number } | null };  // of the list's town or village, else all
type Card = { id: string; address: string; village: string | null; town: string; lon: number; lat: number;
              status: string; summary: string; confidence: number; confidence_label: "High" | "Medium" | "Low";
              kinds: string[]; area_sqft: number | null; before_url: string; after_url: string;
              focus: { x: number; y: number; w: number; h: number } | null;  // where to look, picture fractions
              review: Review | null };
type Property = Card & {
  bbox: [number, number, number, number]; geometry: GeoJSON.Geometry; area_lot_sqft: number;
  views: { view: number; label: string; before_url: string; after_url: string; width_ft: number;
           m_per_px: number; outline: [number, number][][] }[];
  findings: { id: string; kind: string; label: string; level: "likely" | "possible"; summary: string;
              confidence: number; confidence_label: string; area_sqft: number | null; area_low: number | null;
              area_high: number | null; view: number; shape: [number, number][] | null;
              record_check: "maybe_recorded" | "maybe_missing" | "unknown"; record_text: string | null }[];
  record: { fy: number | null; records: number; use: string | null; year_built: number | null;
            bld_area: number | null; res_area: number | null; stories: number | null; style: string | null;
            units: number | null; bldg_val: number | null; land_val: number | null; other_val: number | null;
            total_val: number | null };
  checked: { method: string; before: string; after: string } };
type Review = { status: "confirmed" | "dismissed" | "follow_up"; note: string; by: string; at: string };
```

What the UI relies on beyond the list above (added with the UI, 29 Nov 2026; the API must match):

- **Lists**: `kinds` is comma-separated (`kinds=pool,deck`). `review` is `todo` (this account has not reviewed it),
  `confirmed`, `dismissed` or `follow_up`. `limit` defaults to 50. The list holds results with status `changed` and
  `unsure` only; with `sort=best` every `changed` item comes before every `unsure` one.
- **`/search`**: when the question cannot be read, `understood` is `false` and the list is all changes (never empty
  because of that). `query` holds the filters in force; the UI pages on with `/changes` and those filters.
- **`/changes.geojson`**: a `FeatureCollection` of points. Each feature's `properties` has `id` (required) and, for
  the dot and its label, `status`, `address`, `summary`, `kinds`, `review` (the review status or null).
- **`PUT .../review`** with `status: null` removes the review and answers `null`. A note without a status is not kept.
- **Photos**: a photo that does not exist answers 404 (the UI then says there is no photo for that flight).
  `Card.before_url` and `after_url` are the picture that `focus` refers to.
- **Null fields**: `area_lot_sqft`, every `record` value, `village`, `focus`, `shape` and `record_text` can be null.
- **Errors**: JSON `{error: {code, message}}` as in the rest of the API. 401: the session has ended. 503: no release
  is loaded. 404 on `/properties/{id}`: not in the release.

In a list with `kinds`, a card's `status`, `confidence`, `area_sqft` and `summary` (and the list's `likely`, size
filters and order) are about the matching findings only: a possible pool next to a likely garage is an uncertain pool.
When one of the matching findings is likely, only the likely ones count for size and confidence. An empty list is
"none among the checked properties", and with `coverage.checked` 0 "not checked yet", never "nothing changed".

**Checked** means that the whole property was looked at (the release's main method). Where only single
spots were looked at, the property is **spot checked** (`spot_checked` in towns and coverage, `checked.whole` false on
a property). The spots are the building outlines that MassGIS drew from its 2025 photo, and places that a model
picked. What was confirmed there is listed, but other changes can be missing. So it never counts as checked, it is
never "no visible change", and an empty list must not say that it was checked.

Attribution, wherever photos or parcels show: "MassGIS (Bureau of Geographic Information), Commonwealth of
Massachusetts".

## As built (API 1.5.0, 29 Nov 2026)

What the first implementation fixes where the lines above leave room. Additive; nothing above changes.

- **Release extras.** `parcel_rtree` (R*Tree over parcel boxes, for `/at`); `meta` also holds `schema_version`,
  `attribution` and `place_aliases` (`{name: {town_id, village}}`: village names the records do not use, the Dennis
  village codes, and ZIP codes that the records tie to one place). `result` has a row for every parcel (`not_checked`
  when the pipeline gave none). `address` has one row per street name and per number (`1090 MAIN ST./RTE 6A` = two
  rows; a range `1936-1942` = two numbers). `manifest.json` = `{release, built_at, schema_version, files: [{name,
  size, sha256}]}`. Built by `experiments/ma-assessor/build_release.py`; it documents how villages and summed
  condominium values are chosen.
- **Errors.** The one error shape of the API. `503 assessor_unavailable` when no release is configured, and with
  `Retry-After` while it loads; `404 not_found` for an unknown property, view or photo; `422 validation_error`.
- **Cards.** `before_url` / `after_url` are `""` when the property has no photo; `address` is
  `"No address on record"` for the parcels without an assessor record. `/changes`, `.geojson`, `.csv` and `/search`
  list only `changed` and `unsure` properties. `kinds[].count` = properties with at least one finding of the kind.
- **Review filter.** `review` = `confirmed`, `dismissed`, `follow_up`, `none` (not reviewed by me) or `reviewed`
  (any review of mine). Reviews are the caller's own.
- **PUT review** needs the `X-Earthgrep-Client` header, like every write. `status: null` clears the review and
  answers `null`. `note` is at most 2,000 characters.
- **Photos.** `ETag` per picture; `If-None-Match` gives 304. A URL whose `?r=` is not the current release still gets
  the current picture, with `Cache-Control: private, no-cache`.
- **Search.** The answer also has `source`: `claude`, `rules` (the deterministic reader) or `none` (nothing
  understood: every change, ranked `best`). `words` is made from the filters, not by the model.

## AI check (added 1 Dec 2026)

`POST /properties/{id}/ai-check` (needs the `X-Earthgrep-Client` header) sends the property's spring 2023 and spring
2025 pictures (every view, at most 8, lot line drawn in yellow) to Claude (`EARTHGREP_ASSESSOR_CHECK_MODEL`, default
`claude-opus-5-5`) with the labelling rules of `experiments/ma-assessor/eval/LABELING.md` in short form, and answers
`AiCheck {verdict: "change" | "none" | "unclear", summary, changes: [{kind, label, what, sure, view,
certainty, shape, area_sqft}], model, at,
views}`. It is a single look, not the release's method: it is never written into the release and never counted in the
evaluation. Answers are kept in memory per release and property (asking again is free) and appear as `ai_check` on
`GET /properties/{id}` while the API process keeps them. Spend: only `ANTHROPIC_API_KEY`, never the fallback key; at
most 2 calls at a time and 40 per user per hour; 90 s timeout; each call is booked in `llm_calls`. Errors: 503
`ai_unavailable` (no key, or the API refused), 429 `rate_limited`, 504 `ai_timeout`, 502 `ai_bad_answer`, 404 for an
unknown property or one without photos. The interface (now called "Change Explorer", a research tool) offers it on every
property with photos, prominently where nothing has checked yet. The review marks are no longer shown in the
interface; the review endpoints stay.
