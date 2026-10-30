> **DRAFT** — tool doc stub from the contracts (P02). Owner: P24, P31 (agent 5). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# set_polygon

## Purpose

Builds an area that is not a whole index region (county, city, national parks, near the coast, ...) and makes it the search's mask in the search service.

## Inputs

`search_id`, `label` (scope line), `parts` (each: `strategy` admin | theme | wikidata | padus | web_list, `query`, `country`, `theme`, `osm_relation`, `url`, `names`), `combine` (union | intersect | minus), `buffer_m`.

## Outputs

Per part what was found (with notes like "OSM 0 / Wikidata 15"), area, cells inside, coverage, updated expected count, scope line, `candidates` when a name is ambiguous. Statuses: `ok`, `not_possible`, `unresolved`, `ambiguous_place`, `not_supported` (flag off), `refused`, `error`.

## When to use

After set_scope answered `needs_polygon`. Pick the first strategy that fits: admin boundary, theme recipe per country, Wikidata cross-check when OSM looks incomplete, PAD-US for US public land, combine/buffer, and a list from the web as a last resort. Ask the user when a name is ambiguous.
