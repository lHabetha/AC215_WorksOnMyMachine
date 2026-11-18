> **DRAFT** — tool doc (P30, agent 5). Used as the tool description as-is; may still change a lot. Every result
> ends with `status`, `next` (one sentence) and `budget`.

# set_scope

Opens a search (`search_id="new"`) or changes one: where to search, at 40 or 320 m, which year or which change
between years, what the thing is, how many results to expect. It answers first whether the search is possible at
all. Data exists for every year from 2017 to 2025.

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
  it, so it stays fixed once the search has rounds. On a `change` search the card describes the thing itself as one
  photo shows it, never the change: "Developed land: buildings, pavement", not "Newly developed land: farmland
  before, buildings after". Code adds the before/after question to the result checks itself. Examples are checked
  on one photo against this card (of the year the thing must be in), so a card that asks for "new" or "converted"
  rejects every usable example.
- `expected_results` and `expected_basis`: how many real hits you expect among the places Haiku sees. Leave it out
  if you have no basis; find_examples fills it from the OSM count.
- `potential_results`: places returned and checked, default 100, at most 500. Raise it only when the user asks:
  "all", "every" or a number ("all golf courses in Massachusetts" means 500, "200 solar farms" means 200); a
  plain "golf courses in Massachusetts" keeps 100.
- `visible` and `visible_reason`: can the thing be seen in yearly 10 m satellite embeddings? Not: indoor use,
  ownership, people, events within a year, things much smaller than 10 m (single benches, houses for sale).
- `kind`: which time the user asks about.
  - `newest` (default): 2025. Use it whenever the user names no year.
  - `older_year`: one earlier year, in `year` ("golf courses in Ohio in 2019").
  - `change`: what changed between `year_from` and `year` (`year` defaults to 2025). `direction` is `gained` when
    the places became the thing ("solar farms built since 2018", "new housing between 2017 and 2023") and `lost`
    when they stopped being it ("forest cleared in Maine since 2020", "wetlands lost since 2017"). "Since 2018"
    means `year_from=2018`. Change searches run at 40 m.
  For a change with two things ("farmland turned into solar farms"), this search is about the thing the place must
  be (gained: the thing at the end, solar farms); open a second search for the other thing (farmland) with the same
  area, kind and years, give it examples, and name it in `search(was=...)`. A thing described by the ground it
  replaced is two things in the same way. How the change itself is searched (`method`, `rank`) is chosen in
  `search`, not here.
- `year`, `year_from`, `direction`: as above. Code checks the years: 2017 to 2025, the earlier one first.

## Statuses

| status | meaning | what to do |
|---|---|---|
| `ok` | scope set; `scope_line`, `regions`, `cells`, `scan_cells`, `coverage` | find examples |
| `not_possible` | `reason_code`: outside_coverage, too_few_cells, not_visible, year_not_served | answer the user now with `reason` and the nearest question you can answer |
| `needs_polygon` | `unresolved_terms` are not whole regions | call set_polygon on the same search |
| `not_supported` | polygon scopes are switched off | tell the user; offer the enclosing state or country |
| `ambiguous_place` | `candidates` lists the meanings | ask the user, then call set_scope again on the same search |
| `error` | e.g. an unknown handle | fix the input |

`warnings` matter for the final message: parts of a group outside our coverage ("Europe" without Luxembourg, ...)
must be named. A warning on a `newest` scope whose user words name another year means you probably meant
`older_year` or `change`: call set_scope again on the same search.

The output repeats `kind`, `year`, `year_from` and `direction`, and the scope line names the years:
"Massachusetts · 2019 · 40 m", "Maine · 2020 → 2025, lost · 40 m".

`security` is always `{flags: [], action: "none"}` for now.

## Examples

- "golf courses in Massachusetts" → `regions=["Massachusetts"]`, 40 m → ok, "Massachusetts · 2025 · 40 m".
- "airports in New England and Quebec" → `regions=["New England", "Quebec"]`, 320 m.
- "solar farms in Kenya" → not_possible, outside_coverage.
- "golf courses in Georgia" → ambiguous_place: the US state or the country (outside coverage).
- "golf courses on Cape Cod" → `regions=["Cape Cod"]` → needs_polygon → set_polygon.
- "golf courses in Ohio in 2019" → `kind="older_year"`, `year=2019`.
- "solar farms built in New England since 2018" → `kind="change"`, `year_from=2018`, `direction="gained"`.
- "forest lost in Maine between 2017 and 2023" → `kind="change"`, `year_from=2017`, `year=2023`, `direction="lost"`.
- "golf courses in 2014" → not_possible, year_not_served (data starts in 2017).
