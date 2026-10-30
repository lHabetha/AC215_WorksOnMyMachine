> **DRAFT** — tool doc (P38, agent 7). Used as the tool description as-is; may still change a lot. Every result
> ends with `status`, `next` (one sentence) and `budget`.

# find_feedback

## Purpose

The way back into an earlier search on a follow-up ("half of these are parks", "try again", "show all of them",
"only the big ones"). It returns everything done so far, then makes you write a diagnosis before anything about the
search may change. You only see a search's history through this tool.

## How to call it: always twice

1. `find_feedback(search_id)` returns the record. When `pages` > 1, read every page (`page=2`, ...). The record is never cut.
2. `find_feedback(search_id, diagnosis={...})` checks your diagnosis. Once it is accepted, the search may change (G5).

## The record

Markdown with:
- the new user message, and the earlier messages about this search;
- the scope and the concept card;
- every example (`e1`...) with its source, check label and whether it was accepted;
- every tool call with its one-line result;
- labels by tier;
- every round: type, cells scanned, check bias, diagnosis, the change against the round before, and every result as `r2.15 score tier — reason (instead: ...)`;
- what was shown.

`untried` lists changes not made yet: example sources, check biases, refine (or refine on new labels), the other
resolution, more potential results (only if the user asks), another scope.

## The diagnosis form

- `wants`: what the user wants, in one sentence.
- `complaint`: `wrong_things`, `missing_things`, `too_few`, `too_many`, `wrong_area`, `wrong_detail`, `show_differently`, `try_again`, `new_constraint`, `question_only` or `unclear`.
- `caused_by`: the step that caused it: `scope`, `examples`, `search`, `check` or `show`. Required unless the complaint is show_differently, question_only or unclear.
- `evidence`: what in the record shows it, with refs (`r1.3 and r1.7 are parks`).
- `change`: what to change. Required unless the complaint is question_only or unclear.
- `keep`: what stays as it was.
- `question`: ask the user instead, when the message is unclear. Required for `unclear`.

## Outputs

`record`, `page`, `pages`, `untried`, and after a diagnosis: `diagnosis_accepted` and `redo_from` (the step to start
again from; later steps run again, earlier ones stay). `next` says what to call.

## Statuses

- `ok`: the record page, or the diagnosis was accepted.
- `refused` (G5): the diagnosis came before the record was read in this message, or the form is incomplete. `warnings` says why, and `record` holds page 1.
- `error`: unknown search.

## Rules

- Run it first on every follow-up about an earlier search, also when the user only wants to see the results differently.
- "Try again" must change something real. A round identical to an earlier one is refused (G4). Re-running LR on the same labels does nothing, so pick from `untried`: new examples (other tags, Wikidata, the web), a differently biased check (strict, exclude the look-alikes), another scope or resolution.
- The final message says what changed. Code adds a "Changed since round N" line from the data.

## Examples

- "Half of these are just parks": complaint `wrong_things`, caused_by `check`, change "check excluding parks, then refine". Next: check with bias exclude, search(refine), check, show.
- "Show me all of them": complaint `show_differently`. Next: show(filter="all").
- "Only inside national parks": complaint `new_constraint`, caused_by `scope`. Next: set_polygon, search, check, show.
