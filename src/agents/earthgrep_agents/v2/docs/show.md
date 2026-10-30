> **DRAFT** — tool doc stub from the contracts (P02). Owner: P37 (agent 7). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# show

## Purpose

Sends a round's results to the app with a filter.

## Inputs

`search_id`, `round` (default latest), `filter` (default | all | sure). Change the filter only when the user asked.

## Outputs

Shown (≤ 250), total, shown per tier, note ("250 of 412 shown; the export has all"), scope line. Statuses: `ok`, `refused`, `error`.

## When to use

When the results look right, or the user asks to see them differently. default hides only sure_no; all shows everything; sure shows sure and probable matches.
