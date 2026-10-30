> **DRAFT** — tool doc (P36, agents 7 and 4). Used as the tool description as-is; may still change a lot. Every
> result ends with `status`, `next` (one sentence) and `budget`.

# search

## Purpose

Runs one round of a search: finds the places most like what the search is looking for, inside its scope, at its
resolution, for 2025. The round and every result are saved with the search, so `check`, `show` and `find_feedback`
can read them later.

## Inputs

- `search_id`: the search handle, e.g. `s1`.
- `type`:
  - `initial`: the average of the accepted examples. Places are ranked by how close they are to that average. Needs at least 3 accepted examples.
  - `refine`: logistic regression (LR) trained on this search's labels (examples, checked results and random background cells from the scope), anchored to the initial direction. Use it after a check when the results look wrong. At most 3 refine rounds per message.

Code sets everything else: how many cells to scan, the number of results (the search's potential results: 100 by
default, at most 500, and only the user can raise it), the scope and the resolution.

## Outputs

- `round`, `type`, `results` (places found).
- `already_labelled`: places this search checked before. They keep their labels and are not checked again.
- `cells_in_scope`, `cells_scanned`, `seconds`.
- `changed`: what this round changed against the one before, e.g. "Changed since round 1: LR on 64 labels (was initial)".
- `top`: the 10 best places as refs (`r2.1` = rank 1 of round 2), with score, region and tier.

A round's places are not checked yet. Call `check` next.

## Statuses

- `ok`: the round ran.
- `refused`: a hard rule refused the call. `gate` says which, and `next` says what to do instead:
  - G1: no scope yet, or the search is not possible.
  - G2: an initial search with fewer than 3 accepted examples.
  - G3: a refine round without enough positives.
  - G4: a round identical to an earlier one. A new round must differ in examples, scope, resolution, potential results or type. A refine round also counts as new when its labels changed. Running the same thing again gives the same places, so "try again" has to change something real.
- `error`: the search service failed, too few examples have vectors in our data, or refine is not available.

## When to use

- After `find_examples` says `ready` (or `can_search`), run `search(type="initial")`. The check on the results is the real test, so search early rather than collecting examples for long.
- After `check`, if the results look wrong (look-alikes, a ranking problem), run `search(type="refine")`. If they look right, call `show`.
- If the user asks for logistic regression, use `refine` and say so. The type is never swapped silently.
