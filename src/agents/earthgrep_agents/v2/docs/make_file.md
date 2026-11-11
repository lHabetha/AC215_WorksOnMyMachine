> **DRAFT** — tool doc (make_file). Used as the tool description as-is; may still change. Every result ends with
> `status`, `next` (one sentence) and `budget`.

# make_file

## Purpose

Writes files of one round's results and keeps them with the chat. The app shows each file as a download card under
your answer. This is the only way to make a file: never say a file exists unless make_file returned it.

- `pdf`: a report. Title and scope line, your summary, the round's counts by tier, then a table of the places with
  tier, check score, coordinates, region, area, the image check's reason and a Google Maps link.
- `csv`, `geojson`: the same places as data (every export column plus the map link).

## Inputs

- `search_id`: the search handle, e.g. `s1`.
- `round`: which round. Default: the latest.
- `formats`: any of `pdf`, `csv`, `geojson`. Default: `["pdf"]`. Ask for CSV or GeoJSON only when the user wants data.
- `filter`: which places go in, as in `show`: `default` (all but probably not and sure no), `all`, `sure`. Counts by tier always cover
  the whole round.
- `title`: default the search's title.
- `summary`: for the PDF, in your words: what was searched, what was found, the main look-alikes, what to make of the
  tiers. Plain text in short paragraphs, no markdown. Code adds the counts.

## Outputs

- `round`, `files`: each file's `name`, `format`, `size` (bytes) and `places` (rows in it).

## Statuses

- `ok`: written; the app shows the download cards.
- `refused`: no round yet (run `search` first) or no such round.
- `error`: unknown search.

## When to use

- The user asks for a report, a PDF, a spreadsheet, a file, a download or a map layer of results. No `find_feedback`
  is needed first: it changes nothing.
- Before a search has results there is nothing to put in a file: say so instead.

## The final message

Say in one line what the files hold (e.g. "The PDF report and a CSV of the 64 places are under this answer"). Do not
paste links or invent other file names; the cards are the download.
