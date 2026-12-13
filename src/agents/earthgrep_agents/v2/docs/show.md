> **DRAFT** — tool doc (P37, agent 7). Used as the tool description as-is; may still change a lot. Every result
> ends with `status`, `next` (one sentence) and `budget`.

# show

## Purpose

Sends one round's results to the app (the map and the results sidebar), with a filter. At most 250 places are shown.
The JSON and CSV export always has every result of the round.

## Inputs

- `search_id`: the search handle, e.g. `s1`.
- `round`: which round to show. Default: the latest.
- `filter`: change it only when the user asked.
  - `default`: everything except "sure no". Probably-not comes last, faded on the map.
  - `all`: every place, "sure no" included ("show everything", "show me all of them").
  - `sure`: sure and probable matches only ("only the highly correct ones"). Unsure places stay when their images were too coarse to be sure, and the note says so.

- `energy`: US power plants only, when the user asks for capacity or build year ("solar farms over 50 MW built
  after 2020"). Results get capacity (MW AC) and build year from the EIA registry or OSM, unregistered solar an
  estimate from its footprint (±20 %); results that do not fit, or lack the needed number, are hidden. For "built
  since Y", search the change (set_scope kind change, year_from Y) and set built_after Y.

## Outputs

- `round`, `shown` (≤ 250), `total` (results in the round), `by_tier` (shown per tier).
- `note`, e.g. "250 of 412 shown; the export has all 500; 88 hidden by the filter 'default'".
- `scope_line`, e.g. "Massachusetts · 2025 · 40 m". Repeat it in the final message.
- `energy`: counts (matched a plant, estimated, no data, kept). Say them; call estimates estimates.

When more than 250 places pass the filter, the shown ones are picked by tier (sure first), then search score, then
rank.

## Statuses

- `ok`: sent to the app. A warning says when shown places are not checked yet.
- `refused`: no scope, or no round yet (run `search` first), or no such round.
- `error`: unknown search.

## When to use

- After `check`, when the results look right: `show(search_id)`. Lean towards keeping more results rather than fewer, so keep the default filter unless the user asked otherwise.
- On a follow-up that only asks to see the results differently ("show all of them"): `find_feedback` first, then `show` with the new filter. No new search is needed.
- If you do not call show after your last search, code shows the default view of the latest round of this
  message. To keep an earlier round (a refine came out worse), call show with that round after the refine.

## The final message

After `show`, write the final message. It names the scope line, says when a new search was opened, and for a
follow-up says what changed (code adds a "Changed since round 1: ..." line from the data). Offer to show more when
the note says some places are hidden. Only the user can raise the number of potential results (up to 500).
