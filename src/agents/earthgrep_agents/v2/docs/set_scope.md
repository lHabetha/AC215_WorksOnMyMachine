> **DRAFT** — tool doc stub from the contracts (P02). Owner: P30, P31 (agent 5). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# set_scope

## Purpose

Opens a search (`search_id="new"`) or changes one: region, 40 or 320 m, concept card, expected and potential results. Answers first whether the search is possible at all.

## Inputs

`search_id` (`new` or `s1`), `title`, `user_words`, `regions` (names, ISO codes, groups like New England), `resolution_m` (40 or 320: 320 for things over ~1 km²), `concept_card` (label, 2–4 features, 2–4 look-alikes, sizes, volatile), `expected_results` + basis, `potential_results` (default 100, max 500, only from the user's words), `visible` + reason, `change_over_time`. There is no year: every search runs on 2025.

## Outputs

`search_possible`, `reason_code` / `reason` when not, `scope_line`, resolved `regions`, `unresolved_terms`, `candidates` (ambiguous), cells, scan cells, coverage, expected and potential results, `security` (empty for now). Statuses: `ok`, `not_possible`, `needs_polygon`, `unresolved`, `ambiguous_place`, `refused`, `error`.

## When to use

Always first: nothing else runs before a scope (G1). `set_scope(search_id="new")` is the only Earthgrep tool while the chat has no search. On `not_possible` answer the user at once with the reason. On `needs_polygon` call set_polygon. On `ambiguous_place` ask the user.
