> **DRAFT** — tool doc stub from the contracts (P02). Owner: P36 (agents 7 and 4). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# search

## Purpose

Runs one round: `initial` (the average of the accepted examples) or `refine` (logistic regression on this search's labels plus background cells, anchored to the initial direction).

## Inputs

`search_id`, `type` (initial | refine). Scan depth is set by code only.

## Outputs

Round number, type, result count, places already labelled in this search, cells in scope and scanned, seconds, `changed` line, top 10 refs with scores. Statuses: `ok`, `refused` (G2, G3, G4), `error`.

## When to use

initial needs ≥ 3 accepted examples. refine after a check when the results look wrong, at most 3 per message; with few checked negatives it still runs and warns. A round identical to an earlier one is refused.
