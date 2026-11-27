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
- `change`: the places that became the thing between `year_from` and `year` (gained), or stopped being it (lost).
  Code averages the examples in the year the thing must be in (gained: the later year; lost: the earlier one), sets
  the "is it the thing" line of that year from the examples' own cells, and asks the change index for the places
  that are the thing in that year and were not in the other year. How "were not in the other year" is tested is
  yours to choose (`method`), and so is the order of the places (`rank`) and any second thing (`was`, `was_not`):
  see "Change searches: which way to ask" below. A result's score is how much it changed, not a similarity.

A scope outside the default area (Canada and Latin America; its scope line ends in "slower: outside the default
area") is searched the same way, but each round first reads the cells it scans from slower storage (S3). Expect a
round there to take longer than elsewhere: seconds more for a small scope, up to about a minute for a large one or a
refine round over many cells. `slow_storage_mb` in the output says how much was read. The wait is normal: do not
retry the round, shrink the scope or change the resolution because of it. Tell the user once that it takes longer
(set_scope or set_polygon already said so), not again after every round.

## Inputs

- `search_id`: the search handle, e.g. `s1`.
- `type`:
  - `initial`: the average of the accepted examples. Places are ranked by how close they are to that average. Needs at least 3 accepted examples.
  - `refine`: logistic regression (LR) trained on this search's labels (examples, checked results and random background cells from the scope), anchored to the initial direction. Use it after a check when the results look wrong. At most 3 refine rounds per message. Works on the newest year and on change searches (there it learns from the results checked on the before/after photos, e.g. to drop look-alikes such as fallow fields or graded lots, and keeps the year lines from the examples); not on a single older year yet. On a change search a refine call that names no `was`, `was_not`, `method` or `rank` keeps those of the latest change round (a warning says which); name any of them and the call runs exactly as written. A round that drops a `was` or `was_not` the round before had warns you: its places were not tested for it, so the final message must not say they were.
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

- `method` (change searches only): how code decides that a place was not the thing in the other year.
  - `same_thing`: runs on the examples that were the thing in both years, and each year gets its own line from
    them. The most exact test. It fits a thing that is old and common, where more of it appeared or some of it went
    away.
  - `new_thing`: runs on every example that was the thing in the year it must be in, and uses that year's line in
    both years. It fits a thing that hardly existed in the other year, so that few or no examples stood there in
    both: a new technology, a new kind of building, anything that spread after `year_from`. It is also worth a
    round when `same_thing` ran on only a few of the accepted examples (`examples_used` far below their number).
  - `a_then_b`: the thing is tested only in its own year. The other year is described by `was` alone, which is
    required (`was_year="earlier"` on a gained search, `"later"` on a lost one). It keeps every place that was A
    then and is B now, also where A and B look so alike that the thing's own line cannot tell before from after.
    The loosest test: expect more places, and more of them for the check to sort out.
  - `auto` (default): `same_thing` when at least 3 examples were the thing in both years, otherwise `new_thing`
    with a warning. A method you name is never swapped: it runs or it is refused.
- `rank` (change searches only): the order of the places. `thing` puts first the places most like the thing in the
  year it must be there; `change` the places whose score changed the most. `auto` (default): `thing` for gained,
  `change` for lost. The two orders often return different places, so the other rank is a real second try.

Code sets everything else: how many cells to scan, the number of results (the search's potential results: 100 by
default, at most 500, and only the user can raise it), the scope and the resolution.

## Outputs

- `round`, `type`, `results` (places found).
- `already_labelled`: places this search checked before. They keep their labels and are not checked again.
- `cells_in_scope`, `cells_scanned`, `seconds`.
- `changed`: what this round changed against the one before, e.g. "Changed since round 1: LR on 64 labels (was initial)".
- A change round also gives `method` and `rank` (what ran, `auto` resolved), `examples_used` (the examples the
  method ran on) and `examples_both_years` (how many accepted examples were the thing in both years). `warnings`
  say when `auto` left `same_thing`, and how many examples another method would use.
- `top`: the 10 best places as refs (`r2.1` = rank 1 of round 2), with score, region and tier.

A round's places are not checked yet. Call `check` next.

## Statuses

- `ok`: the round ran.
- `refused`: a hard rule refused the call. `gate` says which, and `next` says what to do instead:
  - G1: no scope yet, or the search is not possible.
  - G2: an initial search with fewer than 3 accepted examples. An older year: 3 that already stood there then
    (find older examples, e.g. on Wikidata by inception date or on the web). A change: 3 that were the thing in the
    years the method needs (`same_thing`: both years; `new_thing`, `a_then_b`: the year the thing must be in), and
    3 of each `was` or `was_not` search in its year.
  - G3: a refine round without enough positives.
  - G4: a round identical to an earlier one. A new round must differ in examples, scope, resolution, potential results or type; on a change search another `method`, `rank`, `was` or `was_not` also makes a new round. A refine round also counts as new when its labels changed. Running the same thing again gives the same places, so "try again" has to change something real.
- `error`: the search service failed, too few examples have vectors in our data, refine is not available (also on
  a single older year), `was` / `was_not` / `method` / `rank` is used outside a change search, `was` names this
  search, or `a_then_b` has no `was` for the other year.

## When to use

- After `find_examples` says `ready` (or `can_search`), run `search(type="initial")`. The check on the results is the real test, so search early rather than collecting examples for long.
- After `check`, if the results look wrong (look-alikes, a ranking problem), run `search(type="refine")`. If they look right, call `show`.
- If the user asks for logistic regression, use `refine` and say so. The type is never swapped silently.

## Change searches: which way to ask

A change question can be asked in more than one way, and which way finds the places depends on the thing. No rule
in code picks a way for a kind of thing: you read the question and the numbers, choose, and change your mind when
the results say so. Think through these before the first round:

1. **What must the place be, and in which year?** That is this search's thing (its examples, its concept card) and
   its direction. Choose the side of the question that has plain, well-mapped examples.
2. **Did the thing exist in the other year?** find_examples reports how many accepted examples were the thing in
   each year and in both. Many in both: `same_thing`. Few or none in both: `new_thing`.
3. **Does the question say what the place was before, or what it became?** Then that second thing gets a search of
   its own, passed as `was`. With `was` you can keep the method from step 2 (the place crossed the thing's line and
   was A) or use `a_then_b` (it was A, it is B, nothing more is asked).
4. **Is the thing defined by its past or by the ground it stands on** (a common thing built on an unusual kind of
   ground, a land use that replaced another)? It can be asked as one narrow thing, usually with `new_thing`, or as
   two plain things: the general thing now, with `was` = what it replaced. Two plain things have far more examples.
   The narrow thing is more exact when it looks different from the general one. If you cannot tell, try both.

Trying is cheap, checking is not: a round costs no model money, a check of 100 places does. When two ways are
plausible, or the first way found little, run them as rounds of the same search (another `method`, `rank`, `was` or
`was_not` makes a new round; a place checked in one round keeps its label in the next), check the first 20 places
of each with `check(round=..., top=20)`, keep the way with more yes answers, check that round in full and show it
(`show` takes the round number). Say in the final message which way you used, in the user's words.

What the results tell you:

| You see | Try |
|---|---|
| Refused: too few examples in both years | `new_thing`, or two plain things with `was` |
| No places, or far fewer than asked for | Another method (`a_then_b` is the loosest), the other `rank`, without `was_not`, more examples |
| Places that already were the thing before | A stricter method (`same_thing` if examples allow), or `refine` |
| Places that became the thing but were the wrong thing before | `was` for the right origin, `was_not` for the wrong one |
| The right kind of change, but good places far down | The other `rank`, or `refine` |

Some checked places beat none: do not give up on the change and answer with a one-year search until at least two
ways have failed, and then say so plainly.
