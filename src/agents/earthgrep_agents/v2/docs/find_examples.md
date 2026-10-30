> **DRAFT** (P34, agent 6). Used as the tool description as is; may still change a lot. Every result ends with
> `status`, `next` (one sentence) and `budget`.

# find_examples

Adds example places to a search and has Haiku check each one on an outlined image in the same call. Accepted
examples (sure or likely yes) shape the initial search. Examples may come from outside the scope: a thing looks the
same elsewhere.

## Inputs

- `search_id`: the search (`s1`).
- `source`: `osm`, `wikidata` or `places`.
- `osm_tags` (osm): e.g. `["leisure=golf_course"]`; several tags = any of them.
- `wikidata_class` (wikidata): the class QID, e.g. `Q1048525` (golf course); subclasses are included.
- `places` (places): named places you found with web search, `{name, near, url}`. They are geocoded; never give
  coordinates you did not find, and every place is checked.
- `region`: where to look (an index region like `US-MA`, or a country); default the search's scope.
- `limit`: candidates this call (default 15, at most 30).

## Outputs

`added`, `accepted` (this call), `total_accepted`, `areas` (distinct areas among accepted), `exists_in_scope` (how
many the source knows in the scope; it updates `expected_results`), and one line per new example: `e7`, source,
name, region, Haiku's label, accepted, reason.

Where only Sentinel-2 (10 m) imagery exists, an example Haiku cannot judge (`unsure`) is accepted as `likely_yes`,
because the source vouches for it; the label says so. Unsure examples are always shown with the results.

Status: `ready` (at least 8 accepted from at least 3 areas: search now), `can_search` (3 to 7 accepted), `cannot`
(fewer than 3), `refused` (no scope yet), `error`.

## Which source for what

| Kind of thing | Best source | Notes |
|---|---|---|
| Land use with a mapped outline: golf courses, quarries, solar farms, landfills, stadiums | `osm` | The outline is the thing. Solar: `plant:source=solar`, not the `power=plant` project boundary |
| Parts of infrastructure: runways, piers, dams | `osm` with the precise tag | `aeroway=runway`, not `aeroway=aerodrome` (mostly grass) |
| Named, notable things with a class: dams, power stations by fuel, ski resorts, race tracks, mines; "largest", operator or brand | `wikidata` | Points only |
| Recent builds newer than OSM, company or brand lists, things nobody tags | web search, then `places` | Names are geocoded |
| Rare things, fewer than 8 known anywhere | any source, anywhere | 3 to 5 accepted examples are enough |

## How to use it

1. OSM with the best tag, then look at what was accepted.
2. Not happy (few accepted, or the wrong kind): other OSM tags, or Wikidata.
3. Still not happy: web search for named places, then `source=places`.
4. Happy: `search(type="initial")`, usually soon after `ready`. The check of the search results is the real test.

Several sources can run in parallel in one turn. Use web search freely to find the right OSM tag, a list of
examples or what a word means.
