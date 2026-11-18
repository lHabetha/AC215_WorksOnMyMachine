> **DRAFT** (P33, agent 6). Used as the tool description as is; may still change a lot. Every result ends with
> `status`, `next` (one sentence) and `budget`.

# check

Haiku looks at one image of each place, with the place outlined in yellow, and scores it from −1 to +1. It sees
the search's concept card (the thing, its features, its look-alikes) and the image only: never names, coordinates,
tags or the expected count. Code caps the score when the image is too coarse for the thing's size, partial, or
too far from the year searched for a fast-changing thing.

**Years.** The images come from the year the search looks at: an older-year search checks every place on a photo
taken within a year of that year. A change round is checked on two images of each place, before (the earlier year)
and after (the later year), each with its date, and the score answers "did the place become the thing" (gained) or
"did it stop being the thing" (lost) between them. If only one of the two images exists, Haiku judges that one image
and a yes is capped, with the reason "one image cannot show the change": at likely (+0.5) with only the after image,
at unsure (0) with only the before image (it shows the start, not the change). Examples are checked on one image of
the year their thing must be in (a change: the later year when gained, the earlier when lost). A label holds the
time it was checked in: a place labelled on another year's photos counts as unchecked here and is checked again;
`r2.15` is checked in round 2's time.

| Label | Score | Means |
|---|---|---|
| sure_yes | +1 | Clearly the thing |
| likely_yes | +0.5 | Most likely; one feature missing or hidden |
| unsure | 0 | Cannot tell |
| likely_no | −0.5 | Most likely something else |
| sure_no | −1 | Clearly not, and Haiku can say what it is instead |

**Examples on coarse images.** An example from OSM, Wikidata or a geocoded web place that Haiku calls `unsure` on a
coarse image (Sentinel-2, 10 m) counts as `likely_yes` (+0.5): the source vouches for it, the image just cannot show
it. It is accepted and seeds the search; Haiku's own label stays visible. Examples that end up unsure are always
shown with the results, marked as examples.

## Inputs

- `search_id`: the search (`s1`).
- `target`: `results` (default: every potential result of `round`, default the latest round), `examples`, or
  `places` with refs in `places` (`e7` = example 7, `r2.15` = round 2, rank 15).
- `top` (results only): check just the first `top` places of the round. A cheap look at a round, for example to
  compare two rounds of a change search (20 places each) before you check the better one in full. The places left
  out stay unchecked, and the diagnosis of a partly checked round is only a hint.
- `bias`: `none`, `strict`, `lenient`, or `exclude` with the look-alikes in `exclude`. Use another bias for "try
  again" or when the diagnosis says the check was too generous or too harsh.
- `features`: rewritten defining features, for this check only.
- `recheck`: check places again that already have a label in this search. A new bias re-checks by itself.

A place this search already checked keeps its label, so a refine round only checks new places. Labels never come
from other searches.

## Outputs

`checked`, `kept_labels`, `tier_counts`, `found` (sure + likely yes) against `expected`, `bands` (yes-rate by rank
band), `instead` (the most common answers for the "no"s), `capped` (labels capped by image sharpness),
`thin_negatives`, and for results a `diagnosis`:

| Diagnosis | Signal | Next step |
|---|---|---|
| on_target | Found close to expected, top 10 mostly yes | show |
| ranking | Yes at the top, falls off early | `search(type="refine")` |
| look_alike | One "instead" answer is at least 40 % of the negatives | `search(type="refine")`; add it to the look-alikes |
| wrong_examples | Under 20 % yes in the top 20 | back to find_examples; refine will not fix it |
| more_than_expected | Found at least twice the expected count | re-check with `bias="strict"`, or raise the expectation |
| imagery | At least 40 % capped or not visible | show, and tell the user the images are too coarse |

Status: `ok`, `refused` (no scope, no round yet), `error`.

## When to use

After every search: every potential result is checked (100 by default, up to 500, about 2–3 minutes for 500).
Refine is always possible after a check, even with few negatives (it then leans on background cells and warns).
A running check always finishes.
