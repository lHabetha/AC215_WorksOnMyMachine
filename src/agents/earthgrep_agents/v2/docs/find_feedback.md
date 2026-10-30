> **DRAFT** — tool doc stub from the contracts (P02). Owner: P38 (agent 7). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# find_feedback

## Purpose

On a follow-up about an earlier search: returns everything done so far, then takes the agent's diagnosis before anything may change.

## Inputs

`search_id`, `page`, `diagnosis` (wants, complaint, caused_by, evidence, change, keep, question).

## Outputs

Without diagnosis: the record (paged, never cut) and the `untried` list. With diagnosis: whether it was accepted and which step the redo starts from. Statuses: `ok`, `refused`, `error`.

## When to use

First on every follow-up (G5), also for show-only follow-ups. Call it twice: read the record, then send the diagnosis. "Try again" must change something real.
