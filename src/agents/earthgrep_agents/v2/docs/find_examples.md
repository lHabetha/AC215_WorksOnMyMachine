> **DRAFT** — tool doc stub from the contracts (P02). Owner: P34 (agent 6). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# find_examples

## Purpose

Adds example places from OSM, Wikidata or named places found on the web, and has Haiku check them in the same call.

## Inputs

`search_id`, `source` (osm | wikidata | places), `osm_tags`, `wikidata_class`, `places` (name, near, url), `region` (default the scope; examples may come from elsewhere), `limit` (15, max 30).

## Outputs

Added, accepted (this call and in total), distinct areas, how many the source knows in the scope, updated expected count, one line per example with its label. Statuses: `ready` (≥ 8 accepted from ≥ 3 areas), `can_search` (3–7), `cannot` (< 3), `refused`, `error`.

## When to use

OSM with the best tag first; not happy: other tags or Wikidata; still not happy: web search for named places, then `source=places`. Search once happy with the examples (usually around `ready`). Source guide (which source suits which kind of thing): TODO by the owner.
