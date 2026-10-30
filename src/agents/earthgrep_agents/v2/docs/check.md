> **DRAFT** — tool doc stub from the contracts (P02). Owner: P32, P33 (agent 6). Used as the tool description as-is; may still
> change a lot. Every result ends with `status`, `next` (one sentence) and `budget`.

# check

## Purpose

Haiku scores places from −1 to +1 (sure_yes, likely_yes, unsure, likely_no, sure_no) on one outlined image each.

## Inputs

`search_id`, `target` (examples | results | places), `round`, `places` (refs), `bias` (none | strict | lenient | exclude), `exclude` (look-alikes), `features` (rewritten), `recheck`.

## Outputs

Checked, labels kept from earlier checks, counts per tier, found vs expected, `diagnosis` (on_target, ranking, look_alike, wrong_examples, more_than_expected, imagery), yes-rate by rank band, top "instead" answers, capped labels, thin negatives. Statuses: `ok`, `refused`, `error`.

## When to use

After every search: every potential result is checked. Refine is always offered in `next`. "Try again" may re-check with another bias. A running check always finishes.
