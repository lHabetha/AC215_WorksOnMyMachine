> **DRAFT** (massgis_look, Massachusetts agent, first version). Used as the tool description as is; may still change.
> Every result ends with `status`, `next` (one sentence) and `budget`.

# massgis_look

Shows you MassGIS's own aerial photos of points in Massachusetts, one image per point and flight year. These are the
sharpest photos of the state: 15 cm per pixel since 2019 (2025 on Cape Cod: 7.5 cm), so you can see single
buildings, pools, docks, sheds and driveways, and compare the same lot across flights. North is up. All flights are in
spring (March to April, leaves off): pools may be under winter covers and floating docks may still be on shore.

Flights: 2025, 2023, 2021, 2019 (15 cm, colour), 2013 (the 2013/14 flight, 30 cm), 2008 (2008/09, 30 cm), 2005 and
2001 (50 cm), 1990 (1990s, 50 cm, black and white). Another year gets the nearest flight.

## Inputs

- `points`: 1 to 4 `{lon, lat, label}` inside Massachusetts. `label` names the point in the captions (a result ref
  such as `r2.14`, or an address).
- `years`: 1 to 4 flight years (default 2025 and 2023). At most 8 images per call.
- `size_m`: image width in metres, 20 to 1,500 (default 120: a house lot and its neighbours; 40 for one roof, 500
  for a street).

## Outputs

`images`: per image its number (`Image 1`, ...), label, lon/lat, `year`, `flight` (with its months), `m_per_px`,
`size_m`, `source` (`original`: MassGIS's own file, full quality; `web`: MassGIS's web tiles, for the older years
and where the original is not on our server yet), or `error` when no image came (outside Massachusetts, no photo). `images_left` in this message (shared with
`look`). Each image follows the result with a caption.

Status: `ok`, `error` (no image at all).

## When to use

- The user asks what is at an address or point in Massachusetts, or whether something there changed between flights.
- To see detail the satellite search cannot show (one building, a pool, a dock) at a result you found.
