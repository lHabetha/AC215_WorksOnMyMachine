> **DRAFT** (parcel_info, Massachusetts agent, first version). Used as the tool description as is; may still change.
> Every result ends with `status`, `next` (one sentence) and `budget`.

# parcel_info

Gives the property tax parcel(s) under points in Massachusetts and their assessor values, from MassGIS's statewide
parcel layer (each town's assessor data; usually the current fiscal year). It never gives owner names or owner
addresses, and you must not look them up elsewhere.

## Inputs

- `points`: 1 to 10 `{lon, lat, label}` inside Massachusetts (put the point on the lot, not on the street).

## Outputs

`found`: per point its label, lon/lat and `parcels` (usually one; condominiums can stack several), each with:
`LOC_ID`, `PROP_ID`, `SITE_ADDR`, `CITY`, `USE_CODE`/`USE_DESC`, `STYLE`, `YEAR_BUILT`, `BLD_AREA` (gross building
area, sq ft), `RES_AREA` (living area, sq ft), `STORIES`, `NUM_ROOMS`, `UNITS`, `LOT_SIZE` with `LOT_UNITS`,
`BLDG_VAL`, `LAND_VAL`, `OTHER_VAL` (other structures valued separately, such as a pool or a shed), `TOTAL_VAL`, `FY`,
`LS_DATE` and `LS_PRICE` (last sale), `ZONING`. Or `error` when no parcel is mapped there.

Status: `ok`, `error` (no parcel at any point).

## When to use

- The user asks about a property: its size, age, use or assessed value.
- To compare what the photos show (a new wing, a pool) with what the assessor records.
