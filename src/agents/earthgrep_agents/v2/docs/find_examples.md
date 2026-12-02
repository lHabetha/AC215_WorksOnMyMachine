> **DRAFT** (P34, agent 6). Used as the tool description as is; may still change a lot. Every result ends with
> `status`, `next` (one sentence) and `budget`.

# find_examples

Adds example places to a search and has Haiku check each one on an outlined image in the same call. Accepted
examples (sure or likely yes) shape the initial search. Examples may come from outside the scope: a thing looks the
same elsewhere. Source `results` takes places this chat has already found and checked, at no cost.

## Inputs

- `search_id`: the search (`s1`).
- `source`: `osm`, `wikidata`, `places` or `results`.
- `osm_tags` (osm): e.g. `["leisure=golf_course"]`; several tags = any of them.
- `wikidata_class` (wikidata): the class QID, e.g. `Q1048525` (golf course); subclasses are included.
- `places` (places): named places you found with web search, `{name, near, url}`. They are geocoded; never give
  coordinates you did not find, and every place is checked.
- `from_search` (results): the search whose checked results to take, e.g. `s1`; default `search_id` itself.
- `recheck` (results): `true` checks them again with Haiku against this search's description (costs checks);
  default `false` keeps their labels.
- `region`: where to look (an index region like `US-MA`, or a country); default the search's scope.
- `limit`: candidates this call (default 15, at most 30). The source's own sample is taken as it comes; a tag that
  also matches parcels or fragments (`landuse=military`, `aeroway=aerodrome`) gives some examples Haiku rejects,
  which is fine: call again or try another tag.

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
| A kind of thing with a property: floating, on a roof, underground | `osm`, the thing's tag plus the property's tag joined by `,` (all must hold) | Floating solar: `generator:source=solar,floating=yes` (OSM marks about 13,000 floating generators); faster and surer than looking up names |
| Named, notable things with a class: dams, power stations by fuel, ski resorts, race tracks, mines; "largest", operator or brand | `wikidata` | Points only |
| Recent builds newer than OSM, company or brand lists, things nobody tags | web search, then `places` | Names are geocoded |
| Rare things, fewer than 8 known anywhere | any source, anywhere | 3 to 5 accepted examples are enough |
| The same kind of thing this chat already found | `results` | Verified on images already, free, and they look like our data |

## Earlier results as examples (`results`)

Takes the sure and likely yes results of a search in this chat (`from_search`, default this search) as accepted
examples: sure ones first, the newest round first, spread over areas, `limit` per call (call again for more; the
answer says how many are left). Their labels come along as copies in this search, so nothing is checked again.
Each example's name says where it came from (`s1 r1.5`). The source search is not changed.

Use it when the user builds on what this chat already found, for example:
- more of the same: "now give me 500" after 100 golf courses (raise the potential results with set_scope first);
- the same thing somewhere else, or a wider area, in a new search ("now the same in Rhode Island");
- a narrower follow-up on the found places ("only the ones next to water"), with `recheck=true`.

Set `recheck=true` when the new search asks for something narrower or different from the source search ("only the
ones with a lake"), so every place is judged against the new description. Results of a different kind of thing are
no examples; use another source.

## How to use it

0. If this chat already found and checked the same kind of thing, start with `results`.
1. OSM with the best tag, then look at what was accepted.
2. Not happy (few accepted, or the wrong kind): other OSM tags, or Wikidata.
3. Still not happy: web search for named places, then `source=places`.
4. Happy: `search(type="initial")`, usually soon after `ready`. The check of the search results is the real test.

Several sources can run in parallel in one turn. Use web search freely to find the right OSM tag, a list of
examples or what a word means.

## Older years and change

Examples describe the ground today. Code tests in which of the searched years each accepted example already was the
thing (its data then and in 2025 agree).

- An older-year search counts only the examples that stood there in that year: `existed`, and `ready` /
  `can_search` count them too. When too few existed, look for older ones: Wikidata with an inception or opening
  date before the year, or named places from the web.
- A change search counts the examples that were the thing in the year it must be in (gained: the later year, lost:
  the earlier one): `existed`. `existed_both` says how many were the thing in both years, and a warning gives the
  count per year. The search methods use them differently: `same_thing` needs 3 that were the thing in both years,
  `new_thing` and `a_then_b` run on the ones of the year the thing must be in. So a thing that hardly existed in
  the earlier year is still searchable; older examples are only needed if you want `same_thing`.
- For a change with two things ("farmland turned into solar farms"), the other thing gets its own search with its
  own examples, named later in `search(was=...)`. Its examples must have been that thing in the year `was` names
  (the earlier year by default): the warning's count for that year is the one that matters there.

On a change search, good examples are plain places of the thing, old or recent. Haiku checks them on one photo
against the concept card. If it rejects most of them as "not new", "established" or "long-standing", the card
describes the change instead of the thing: call set_scope again on the same search with a card of the thing itself
(allowed while the search has no rounds), then run find_examples again.

