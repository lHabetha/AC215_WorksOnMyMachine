> **DRAFT** (look, Alvin). Used as the tool description as is; may still change a lot. Every result ends with
> `status`, `next` (one sentence) and `budget`.

# look

Shows you the image of each place yourself, so you can say what is there and catch a wrong check. Haiku's check saw
one image per place; you saw none until you look. The image comes from the sharpest source at the place (NAIP aerial
photos in the US, national orthophotos, CBERS in Brazil, Esri World Imagery, Sentinel-2 at 10 m last), sized to the
place itself, so it is often sharper than the one Haiku saw. North is up; the place is outlined in yellow.

Each image follows the result as `Image 1`, `Image 2`, ... with a caption: the ref, the source, metres per pixel,
the width and the date. A change round's result comes as a pair: `Image 1: r2.4 (before, 2018)` and
`Image 2: r2.4 (after, 2025)`. At 10 m per pixel (Sentinel-2) small things cannot be seen: say so rather than guess.

## Inputs

- `search_id`: the search (`s1`).
- `places`: up to 4 refs to look at (`e7` = example 7, `r4.78` = round 4, rank 78).
- `size_m`: image width in metres (200–4,000). Default: about 1.6 x the place. Zoom out for a place that is part of
  something larger, in for detail.
- `year`: photos taken within a year of this year (2017–2025), e.g. to see what a place was before. Default: the year
  the search looks at; for a result of a change round, a before and an after photo (two images, two captions).
- `relabel`: your own label for places you looked at **in this message**: `{ref, label, reason}`, with `label` one of
  `sure_yes`, `likely_yes`, `unsure`, `likely_no`, `sure_no` and `reason` what you saw ("rows of solar panels").
  It counts over Haiku's label: refine learns from it, show filters by it, a later check keeps it. Relabel only from
  what the image shows, never from a hunch.

## Outputs

`looked` (per image: `image` number, lon/lat, `source`, `m_per_px`, `size_m`, `captured`, `year` and `side` (before
or after) when asked for a year, the label that counts now
with `label_by` and its `reason`, or `error` when no image came), `relabelled` (`ref`, `was`, `now`, `was_by`) and
`images_left` (20 per message).

Status: `ok`, `refused` (relabel of a place you have not looked at in this message), `error` (unknown refs, no image).

## When to use

- The user asks what a place is ("What is r4.78 at 32.66, -114.53? Look it up and tell me what is there."): look,
  say what you see and on which image, and whether it is what the search is for. No find_feedback is needed.
- A label looks wrong: Haiku's reason does not fit, the image it had was coarse, or the user doubts it. If you see
  it differently, relabel and say in the final message that you overrode the image check, on which places and why.
- Not for checking many places: `check` does that. A handful of looks per message is enough.
