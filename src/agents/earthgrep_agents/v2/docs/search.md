> **DRAFT** — tool doc (P36, agents 7 and 4). Used as the tool description as-is; may still change a lot. Every
> result ends with `status`, `next` (one sentence) and `budget`.

# search

## Purpose

Runs one round of a search: finds the places most like what the search is looking for, inside its scope, at its
resolution, in the scope's year. The round and every result are saved with the search, so `check`, `show` and
`find_feedback` can read them later. What the round does follows the scope's `kind` (set_scope):

- `newest`: 2025, as described below.
- `older_year`: the same search on that year's data (it can take a minute or two). Examples are things that exist
  today, so code keeps only those that already stood there in that year (their data then and in 2025 agree); the
  output says how many were left out.
- `change`: what became the thing between `year_from` and `year` (gained), or stopped being it (lost). Code keeps
  the examples that were the thing in both years, sets the "is it the thing" line of each year from them, and asks
  the change index for the places that crossed it. A result's score is how much it changed, not a similarity.

## Inputs

- `search_id`: the search handle, e.g. `s1`.
- `type`:
  - `initial`: the average of the accepted examples. Places are ranked by how close they are to that average. Needs at least 3 accepted examples.
  - `refine`: logistic regression (LR) trained on this search's labels (examples, checked results and random background cells from the scope), anchored to the initial direction. Use it after a check when the results look wrong. At most 3 refine rounds per message. Works on the newest year and on change searches (there it learns from the results checked on the before/after photos, e.g. to drop look-alikes such as fallow fields or graded lots, and keeps the year lines from the examples); not on a single older year yet.
- `was` (change searches only, optional): another search of this chat whose accepted examples describe what the
  places had to be in the earlier year, for questions with two things ("farmland turned into solar farms": the
  change search is about solar farms, `was` names a search with farmland examples). Open that search with set_scope
  (the same area, `kind="change"` and the same years, so find_examples counts the examples that existed then) and fill
  it with find_examples first; it needs no search round of its own.
- `was_year` (with `was`): `earlier` (default: what the places were before) or `later` (what they became, for a lost
  change: "forest that became housing" = lost forest, `was` = housing, `was_year="later"`).
- `was_not` (change searches only, optional, at most 3): other searches of this chat whose examples describe what
  the places must NOT have been in the earlier year. The check asks only whether a place became the thing, not what it
  was before, so use it when results were often another thing before (with `was` = farmland, places that were forest
  in the before photo: `was_not` names a search with forest examples). Open and fill that search like a `was` search. A place stays only if it scores below
  the line of that search's examples in the earlier year. If this leaves fewer than half the potential results, code
  runs the round again without `was_not` and keeps the longer list; a warning says so.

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
  - G2: an initial search with fewer than 3 accepted examples (older years and change: 3 that already existed then;
    find older examples, e.g. on Wikidata by inception date or on the web).
  - G3: a refine round without enough positives.
  - G4: a round identical to an earlier one. A new round must differ in examples, scope, resolution, potential results or type. A refine round also counts as new when its labels changed. Running the same thing again gives the same places, so "try again" has to change something real.
- `error`: the search service failed, too few examples have vectors in our data, refine is not available (also on
  a single older year), or `was` / `was_not` is used outside a change search or names this search.

## When to use

- After `find_examples` says `ready` (or `can_search`), run `search(type="initial")`. The check on the results is the real test, so search early rather than collecting examples for long.
- After `check`, if the results look wrong (look-alikes, a ranking problem), run `search(type="refine")`. If they look right, call `show`.
- If the user asks for logistic regression, use `refine` and say so. The type is never swapped silently.
