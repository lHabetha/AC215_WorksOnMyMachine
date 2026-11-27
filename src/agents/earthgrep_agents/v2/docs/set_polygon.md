> **DRAFT** — tool doc (P31, agent 5). Used as the tool description as-is; may still change a lot. Every result
> ends with `status`, `next` (one sentence) and `budget`.

# set_polygon

Builds an area that is not a whole index region and makes it the search's mask, for example a county, a city, the
national parks of a country, or the land within 5 km of a coast. Searches then scan only the cells inside it.

## When to use

After set_scope answered `needs_polygon` for the same search, which also set the resolution. Build the whole area
in one call: the regions set_scope did resolve can be parts too (an admin part such as "Massachusetts").

## Inputs

- `search_id`: the search's handle (`s1`).
- `label`: the scope line the user sees, e.g. "Middlesex County, MA", "63 US national parks".
- `parts`: 1 to 20 parts, each with a `strategy`:
  - `admin`: an administrative boundary by name: county, city, district, municipality, state. Set `country` (ISO2).
    Narrow it after a comma: "Middlesex County, Massachusetts", "Córdoba, Argentina".
  - `theme`: a recipe per `theme` and `country` (required): national_parks, protected_areas, nature_reserves,
    military, forests (5 km² or more), indigenous_lands, islands, lakes, coastline (a line: give `buffer_m`),
    airports, cities. Tagging differs by country, and the recipe knows it: UK national parks are IUCN class V,
    Argentina tags protection_title, and US national parks come from PAD-US (the 63 parks, not the 420+ NPS units).
  - `padus`: US public land from PAD-US. `theme`: national_parks, nps_units, national_forests, wilderness,
    wildlife_refuges, national_monuments, blm_land, state_parks; or a unit name in `query` ("Yellowstone").
  - `wikidata`: when OSM looks incomplete. `query` = the Wikidata class QID (Q46169 national park) and `country`.
    Each item's OSM relation (P402) becomes part of the area; the note says "OSM n / Wikidata m".
  - `web_list`: last resort. `names` (and `url`) of a list found with web search; each name is looked up as a
    boundary, and the names not found are listed.
  - Any part: `osm_relation` (from a candidate list or Wikidata) wins over the query.
- `combine`: `union` (default), `intersect`, or `minus` (the first part minus the rest).
- `buffer_m`: grow (or shrink, negative) by metres. Line parts such as a coastline are buffered first, before
  they are combined, so "land in a county within 5 km of the coast" = intersect(county, coastline) with buffer_m 5000.

## Statuses

| status | meaning | what to do |
|---|---|---|
| `ok` | mask stored: `area_km2`, `cells`, `scan_cells`, `coverage` (share in our index), updated `expected_results` | find examples or search |
| `ambiguous_place` | `candidates` with their osm_relation | ask the user, then call again with `osm_relation` |
| `unresolved` | a part found nothing; `next` names the strategy to try | try that strategy |
| `not_possible` | outside our 49 countries, or fewer than 16 cells | answer the user now |
| `not_supported` | polygon scopes are off | tell the user; offer the enclosing state or country |
| `error`, `refused` | e.g. a theme without a country, no resolution yet | fix the input / call set_scope |

Coastal and marine areas cover little of our index (it has no water cells); a coverage below 90 % comes with a
warning to mention.

## Examples

- "golf courses in Middlesex County, Massachusetts": `parts=[{strategy: admin, query: "Middlesex County,
  Massachusetts", country: "US"}]`, label "Middlesex County, MA".
- "campgrounds in US national parks": `parts=[{strategy: padus, query: "national parks", theme: "national_parks"}]`.
- "solar farms within 10 km of the Dutch coast": `parts=[{strategy: theme, query: "coastline", theme: "coastline",
  country: "NL"}]`, `buffer_m: 10000`.
- "parks in Utah minus wilderness": `parts=[{admin "Utah"}, {padus theme wilderness}]`, `combine: minus`.
