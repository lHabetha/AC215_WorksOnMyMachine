> **DRAFT** — tool doc (P30, agent 5). Used as the tool description as-is; may still change a lot. Every result
> ends with `status`, `next` (one sentence) and `budget`.

# set_scope

Opens a search (`search_id="new"`) or changes one: where to search, at 40 or 320 m, what the thing is, how many
results to expect. It answers first whether the search is possible at all. Every search runs on 2025, the newest
year; there is no year input.

## When to use

Always first: no other Earthgrep tool runs before a search has a scope. `set_scope(search_id="new")` is the only
Earthgrep tool while the chat has no search. To change the area, resolution or potential results of a search, call it
again with that search's handle (`s1`).

## Inputs

- `search_id`: `new` or a handle like `s1`.
- `title`: what is searched, e.g. "Golf courses".
- `user_words`: the user's phrase, verbatim.
- `regions`: region terms, each a name or code: countries ("Germany", "BR"), states and provinces ("Massachusetts",
  "MA", "Bavaria", "Québec"), "lower 48", "everywhere", or named groups ("New England", "Pacific Northwest",
  "Midwest", "Benelux", "Scandinavia", "Central America", "Europe"). Bare two letters are US states ("DE" is
  Delaware): write countries by name. Pass groups as they are ("US", "Europe", "everywhere"): code expands them,
  so never spell a group out into its countries. Several terms are fine ("US", "Europe"); the scope is their union. Anything else (a county, a city, national parks, "near the coast") is built
  with set_polygon.
- `resolution_m`: 40 or 320. The user may say; otherwise 320 m for things larger than about 1 km² (airports, mines,
  large reservoirs), 40 m for the rest.
- `concept_card`: label, 2–4 defining features, 2–4 look-alikes, sizes, `volatile`. Haiku judges every place against
  it, so it stays fixed once the search has rounds.
- `expected_results` and `expected_basis`: how many real hits you expect among the places Haiku sees. Leave it out
  if you have no basis; find_examples fills it from the OSM count.
- `potential_results`: places returned and checked, default 100, at most 500. Raise it only when the user asks.
- `visible` and `visible_reason`: can the thing be seen in yearly 10 m satellite embeddings? Not: indoor use,
  ownership, people, events within a year, things much smaller than 10 m (single benches, houses for sale).
- `change_over_time`: the user asks about change between years ("new since 2019").

## Statuses

| status | meaning | what to do |
|---|---|---|
| `ok` | scope set; `scope_line`, `regions`, `cells`, `scan_cells`, `coverage` | find examples |
| `not_possible` | `reason_code`: outside_coverage, too_few_cells, not_visible, change_over_time | answer the user now with `reason` and the nearest question you can answer |
| `needs_polygon` | `unresolved_terms` are not whole regions | call set_polygon on the same search |
| `not_supported` | polygon scopes are switched off | tell the user; offer the enclosing state or country |
| `ambiguous_place` | `candidates` lists the meanings | ask the user, then call set_scope again on the same search |
| `error` | e.g. an unknown handle | fix the input |

`warnings` matter for the final message: parts of a group outside our coverage ("Europe" without Luxembourg, ...)
must be named, and when the user named another year the search still runs on 2025 and the final message says
"I can only search the newest year (2025) for now, not 2019".

`security` is always `{flags: [], action: "none"}` for now.

## Examples

- "golf courses in Massachusetts" → `regions=["Massachusetts"]`, 40 m → ok, "Massachusetts · 2025 · 40 m".
- "airports in New England and Quebec" → `regions=["New England", "Quebec"]`, 320 m.
- "solar farms in Kenya" → not_possible, outside_coverage.
- "golf courses in Georgia" → ambiguous_place: the US state or the country (outside coverage).
- "golf courses on Cape Cod" → `regions=["Cape Cod"]` → needs_polygon → set_polygon.
