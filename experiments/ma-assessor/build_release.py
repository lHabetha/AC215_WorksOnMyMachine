"""Build one assessor release: parcels + assessor records + the change pipeline's outputs -> assessor.sqlite and
manifest.json (docs/assessor/CONTRACT.md "Release"). Runs in the geo env (geopandas, Python 3.12):

    ~/earthgrep-work/ma-env/bin/python experiments/ma-assessor/build_release.py \
        --base ~/earthgrep-work/ma-data/base --out ~/earthgrep-work/ma-data/release-dev \
        [--results results.jsonl] [--photos photos.jsonl --packs DIR] [--release NAME]

Inputs
- base/parcels.parquet (EPSG:6348, LOC_ID, town_id, town) and base/records.parquet (build_parcels.py; no owner
  columns exist in them).
- results.jsonl (optional): one object per parcel {parcel_id, status, summary, confidence, method, findings: [{kind,
  label?, level, summary, confidence, area_sqft, area_low, area_high, lon, lat, view, shape}]}. Parcels without a
  line are `not_checked`.
- photos.jsonl (optional): one object per view with the contract's photo columns; --packs is the folder of the
  photos-*.pack files they point into (copied into the release, offsets checked).

Every input row is validated; an unknown parcel, a bad number or an inconsistent status stops the build with the line
number. The output folder must not already hold a release (releases are never overwritten), unless --force.

Choices (documented here because the data does not say them):
- A parcel's values are the sums of its records (condominiums); FY is the newest record's; year built, use, style and
  stories come from the record with the highest total value.
- Village per parcel, only where the records name it: Barnstable from the end of SITE_ADDR; Dennis from its street
  codes (DE Dennis, ED East Dennis, WD West Dennis, SD South Dennis, DP Dennis Port); Yarmouth from CITY; Falmouth from
  the ZIP's USPS place name (02536 East Falmouth, 02540 Falmouth, 02543 Woods Hole, 02556 North Falmouth, 02574 West
  Falmouth). Other towns: no village.
- Village names people use that the records do not (Buzzards Bay, Harwich Port, ...) go into meta.place_aliases with
  their town, so a typed place still ranks (never hides) results. [verify] list written from general knowledge.
"""

import argparse
import hashlib
import json
import math
import re
import shutil
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "common"))
from earthgrep.assessor.address import RecordAddress, parse_record, place_key, title_case  # noqa: E402
from earthgrep.assessor.records import Record, record_check  # noqa: E402
from earthgrep.assessor.schema import (  # noqa: E402
    AFTER_YEAR,
    ATTRIBUTION,
    BEFORE_YEAR,
    INDEXES,
    KIND_LABELS,
    LEVELS,
    SCHEMA,
    SCHEMA_VERSION,
    STATUSES,
)

SQFT_PER_M2 = 10.763910416709722
DENNIS, YARMOUTH, FALMOUTH, BARNSTABLE = 75, 351, 96, 20
DENNIS_CODES = {"DE": "DENNIS", "ED": "EAST DENNIS", "WD": "WEST DENNIS", "SD": "SOUTH DENNIS", "DP": "DENNIS PORT"}
YARMOUTH_CITY = {"WEST YARMOUTH": "WEST YARMOUTH", "W YARMOUTH": "WEST YARMOUTH", "SOUTH YARMOUTH": "SOUTH YARMOUTH",
                 "S YARMOUTH": "SOUTH YARMOUTH", "YARMOUTH PORT": "YARMOUTH PORT"}  # fmt: skip
FALMOUTH_ZIP = {"02536": "EAST FALMOUTH", "02540": "FALMOUTH", "02543": "WOODS HOLE", "02556": "NORTH FALMOUTH",
                "02574": "WEST FALMOUTH"}  # fmt: skip
# Village names in use that the records do not carry: alias -> (town id, village in the data or None). [verify]
ALIASES: dict[str, tuple[int, str | None]] = {
    "Marstons Mills": (20, "MARSTON MILLS"), "Barnstable Village": (20, "BARNSTABLE"), "Hyannis Port": (20, None),
    "Hyannisport": (20, None), "Craigville": (20, None), "Wianno": (20, None), "Santuit": (20, None),
    "Cummaquid": (20, None), "Buzzards Bay": (36, None), "Sagamore": (36, None), "Sagamore Beach": (36, None),
    "Pocasset": (36, None), "Cataumet": (36, None), "Monument Beach": (36, None), "Bournedale": (36, None),
    "East Brewster": (41, None), "West Brewster": (41, None), "North Chatham": (55, None), "South Chatham": (55, None),
    "West Chatham": (55, None), "Chathamport": (55, None), "Dennisport": (75, "DENNIS PORT"),
    "North Eastham": (86, None), "Teaticket": (96, None), "Hatchville": (96, None), "Waquoit": (96, None),
    "Davisville": (96, None), "Menauhant": (96, None), "Sippewissett": (96, None), "Quissett": (96, None),
    "Falmouth Heights": (96, None), "Silver Beach": (96, None), "Harwich Port": (126, None),
    "Harwichport": (126, None), "East Harwich": (126, None), "West Harwich": (126, None),
    "North Harwich": (126, None), "South Harwich": (126, None), "Pleasant Lake": (126, None),
    "New Seabury": (172, None), "Popponesset": (172, None), "East Orleans": (224, None),
    "South Orleans": (224, None), "East Sandwich": (261, None), "Forestdale": (261, None), "North Truro": (300, None),
    "South Wellfleet": (318, None), "Bass River": (351, None), "Yarmouthport": (351, "YARMOUTH PORT"),
}  # fmt: skip
_PACK_RX = re.compile(r"^photos-[A-Za-z0-9_.-]+\.pack$")


class BuildError(Exception):
    pass


def fail(msg: str) -> None:
    raise BuildError(msg)


# ---- records -> parcel values and addresses --------------------------------------------------------------------------


def _int(v: Any) -> int | None:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return int(v)


def _stories(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 < f < 60 else None


def _year(v: Any) -> int | None:
    y = _int(v)
    return y if y and 1600 <= y <= 2100 else None


def _str(v: Any) -> str | None:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    return s or None


def record_village(town_id: int, rec: dict[str, Any], parsed: RecordAddress | None) -> str | None:
    if town_id == BARNSTABLE or town_id == DENNIS:
        return parsed.village if parsed else None
    if town_id == YARMOUTH:
        return YARMOUTH_CITY.get((_str(rec.get("CITY")) or "").upper())
    if town_id == FALMOUTH:
        return FALMOUTH_ZIP.get(_str(rec.get("ZIP")) or "")
    return None


def summarise(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum the records of one parcel (condominiums): values and areas summed, descriptive fields from the record with
    the highest total value, FY the newest."""
    main = max(recs, key=lambda r: (_int(r["TOTAL_VAL"]) or 0, _int(r["BLDG_VAL"]) or 0))
    out: dict[str, Any] = {}
    for col, key in (("BLDG_VAL", "bldg_val"), ("LAND_VAL", "land_val"), ("OTHER_VAL", "other_val"),
                     ("TOTAL_VAL", "total_val"), ("BLD_AREA", "bld_area"), ("RES_AREA", "res_area"),
                     ("UNITS", "units")):  # fmt: skip
        vals = [_int(r[col]) for r in recs]
        nums = [v for v in vals if v is not None]
        if any(v is not None and v < 0 for v in vals):
            fail(f"negative {col} on parcel {main['LOC_ID']}")
        out[key] = sum(nums) if nums else None
    out["fy"] = max((_int(r["FY"]) or 0) for r in recs) or None
    years = [y for y in (_year(r["YEAR_BUILT"]) for r in recs) if y]
    out["year_built"] = _year(main["YEAR_BUILT"]) or (Counter(years).most_common(1)[0][0] if years else None)
    out["use_code"] = _str(main.get("USE_CODE"))
    out["use_desc"] = _str(main.get("USE_DESC"))
    out["style"] = title_case(_str(main.get("STYLE")) or "") or None
    out["stories"] = _stories(main.get("STORIES"))
    out["records"] = len(recs)
    return out


# The records' spelling -> the village's own name (GNIS, US Post Office: "Marstons Mills")
VILLAGE_NAMES = {"Marston Mills": "Marstons Mills"}


def village_name(text: str) -> str:
    """A village of the records as people write it. Matching ignores the difference (address.place_key)."""
    t = title_case(text)
    return VILLAGE_NAMES.get(t, t)


def addresses_of(
    parcel_id: str, town_id: int, town: str, recs: list[dict[str, Any]]
) -> tuple[str, str | None, list[tuple]]:
    """(display address, village, address rows) of one parcel."""
    codes = DENNIS_CODES if town_id == DENNIS else None
    parsed: list[tuple[RecordAddress, str | None]] = []
    for r in recs:
        pa = parse_record(_str(r.get("SITE_ADDR")), _str(r.get("ADDR_NUM")), _str(r.get("FULL_STR")),
                          _str(r.get("LOCATION")), codes)  # fmt: skip
        if pa is not None:
            parsed.append((pa, record_village(town_id, r, pa)))
    villages = Counter(v for _, v in parsed if v)
    village = village_name(villages.most_common(1)[0][0]) if villages else None
    rows: set[tuple] = set()
    for pa, v in parsed:
        pk = place_key(v or town)
        for s in pa.streets:
            nums = pa.number.numbers if pa.number else (None,)
            for n in nums:
                rows.add((parcel_id, n, pa.number.text if pa.number else None, s.display, s.key, s.core, pk,
                          pa.unit, pa.display))  # fmt: skip
    if not parsed:
        return "", village, []
    if len(parsed) == 1:
        display = parsed[0][0].display
    else:
        base = Counter(
            " ".join(x for x in ((str(pa.number.number) if pa.number else ""),
                                 " / ".join(s.display for s in pa.streets)) if x)  # fmt: skip
            for pa, _ in parsed
        )
        display = sorted(base.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    # Records write 0 or 9999 when a lot has no house number: nobody calls it "0 Colonial Dr"
    display = re.sub(r"^(?:0+|9999)\s+(?=\S)(.*)$", r"\1 (no number)", display)
    return display, village, sorted(rows, key=lambda t: (t[4], t[1] if t[1] is not None else -1, t[7] or ""))


# ---- pipeline inputs -------------------------------------------------------------------------------------------------


def _num(obj: dict, key: str, where: str, lo: float | None = None, hi: float | None = None, null: bool = True) -> Any:
    v = obj.get(key)
    if v is None:
        if not null:
            fail(f"{where}: {key} is missing")
        return None
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        fail(f"{where}: {key} is not a number: {v!r}")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        fail(f"{where}: {key}={v} is outside [{lo}, {hi}]")
    return v


def _text(obj: dict, key: str, where: str, null: bool = False, max_len: int = 2000) -> str | None:
    v = obj.get(key)
    if v is None and null:
        return None
    if not isinstance(v, str) or not v.strip():
        fail(f"{where}: {key} must be a non-empty string, got {v!r}")
    if len(v) > max_len:
        fail(f"{where}: {key} is longer than {max_len} characters")
    return v.strip()


OUTLINE_MAX = 200.0  # a parcel line may leave the picture of a large parcel (a view shows 120 m of it), but not by more


def _fractions(v: Any, where: str, key: str, leave: float = 0.0) -> list[list[float]]:
    """Points in picture fractions 0..1; with `leave` they may lie that far outside (they are kept as they are: a line
    cut off at the picture's edge would draw a lot line that does not exist)."""
    if not isinstance(v, list) or len(v) < 3:
        fail(f"{where}: {key} must be a list of at least 3 [x, y] points")
    out = []
    for p in v:
        if not (isinstance(p, list) and len(p) == 2 and all(isinstance(c, int | float) for c in p)):
            fail(f"{where}: {key} has a point that is not [x, y]: {p!r}")
        if not all(-0.001 - leave <= c <= 1.001 + leave for c in p):
            fail(f"{where}: {key} has a point outside the picture (0..1): {p!r}")
        out.append([round(float(c if leave else min(1, max(0, c))), 5) for c in p])
    return out


def read_jsonl(path: Path) -> list[tuple[int, dict]]:
    out = []
    with path.open() as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                fail(f"{path.name}:{i}: not JSON ({e})")
            if not isinstance(obj, dict):
                fail(f"{path.name}:{i}: not a JSON object")
            out.append((i, obj))
    return out


def validate_photos(path: Path, parcels: set[str], packs: dict[str, int]) -> list[tuple]:
    rows, seen = [], set()
    for i, o in read_jsonl(path):
        w = f"{path.name}:{i}"
        pid = o.get("parcel_id")
        if pid not in parcels:
            fail(f"{w}: unknown parcel_id {pid!r}")
        view = o.get("view")
        if not isinstance(view, int) or isinstance(view, bool) or not 0 <= view < 100:
            fail(f"{w}: view must be an integer 0..99, got {view!r}")
        if (pid, view) in seen:
            fail(f"{w}: parcel {pid} view {view} appears twice")
        seen.add((pid, view))
        label = _text(o, "label", w, max_len=80)
        west, south, east, north = (_num(o, k, w, null=False) for k in ("west", "south", "east", "north"))
        if not (west < east and south < north) or not (100_000 < west < 900_000 and 4_000_000 < south < 5_500_000):
            fail(f"{w}: bounds are not EPSG:6348 metres with west < east and south < north")
        px = _num(o, "px", w, 16, 8192, null=False)
        if not isinstance(px, int):
            fail(f"{w}: px must be an integer")
        mpp = _num(o, "m_per_px", w, 0.01, 10, null=False)
        if abs((east - west) / px - mpp) > 0.05 * mpp:
            fail(f"{w}: m_per_px {mpp} does not match the bounds and px")
        rings = o.get("outline")
        if not isinstance(rings, list) or not rings:
            fail(f"{w}: outline must be a list of rings")
        outline = [_fractions(r, w, "outline", OUTLINE_MAX) for r in rings]
        cols: list[Any] = []
        for which in ("before", "after"):
            pack = o.get(f"{which}_pack")
            if not isinstance(pack, str) or not _PACK_RX.match(pack):
                fail(f"{w}: {which}_pack must be a photos-*.pack file name, got {pack!r}")
            if pack not in packs:
                fail(f"{w}: {which}_pack {pack} is not in --packs")
            off = _num(o, f"{which}_off", w, 0, null=False)
            ln = _num(o, f"{which}_len", w, 1, 20_000_000, null=False)
            if not (isinstance(off, int) and isinstance(ln, int)) or off + ln > packs[pack]:
                fail(f"{w}: {which} bytes {off}+{ln} are not inside {pack} ({packs[pack]} bytes)")
            cols += [pack, off, ln]
        shift = _num(o, "shift_m", w, 0, 50)
        rows.append((pid, view, label, west, south, east, north, px, mpp, json.dumps(outline, separators=(",", ":")),
                     *cols, shift))  # fmt: skip
    return rows


def validate_results(
    path: Path, parcels: dict[str, dict], views: dict[str, set[int]] | None
) -> tuple[list[tuple], list[tuple], str | None]:
    """(result rows, finding rows, the most common method)."""
    results, findings, methods, seen = [], [], Counter(), set()
    for i, o in read_jsonl(path):
        w = f"{path.name}:{i}"
        pid = o.get("parcel_id")
        if pid not in parcels:
            fail(f"{w}: unknown parcel_id {pid!r}")
        if pid in seen:
            fail(f"{w}: parcel {pid} has two results")
        seen.add(pid)
        status = o.get("status")
        if status not in STATUSES:
            fail(f"{w}: status must be one of {STATUSES}, got {status!r}")
        summary = _text(o, "summary", w)
        conf = _num(o, "confidence", w, 0, 1, null=False)
        method = _text(o, "method", w, max_len=200)
        methods[method] += 1
        fs = o.get("findings") or []
        if not isinstance(fs, list):
            fail(f"{w}: findings must be a list")
        p = parcels[pid]
        rec = Record(fy=p["fy"], records=p["records"], year_built=p["year_built"], bld_area=p["bld_area"],
                     bldg_val=p["bldg_val"], other_val=p["other_val"])  # fmt: skip
        levels, kinds, areas = [], [], []
        for j, f in enumerate(fs):
            fw = f"{w} finding {j}"
            if not isinstance(f, dict):
                fail(f"{fw}: not an object")
            kind = f.get("kind")
            if not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", kind):
                fail(f"{fw}: kind must be a lower-case word, got {kind!r}")
            label = f.get("label") or KIND_LABELS.get(kind)
            if not isinstance(label, str) or not label.strip():
                fail(f"{fw}: unknown kind {kind!r} needs a label")
            level = f.get("level")
            if level not in LEVELS:
                fail(f"{fw}: level must be one of {LEVELS}, got {level!r}")
            fsum = _text(f, "summary", fw)
            fconf = _num(f, "confidence", fw, 0, 1, null=False)
            area, lo, hi = (_num(f, k, fw, 0, 5_000_000) for k in ("area_sqft", "area_low", "area_high"))
            if area is not None and ((lo is not None and lo > area) or (hi is not None and hi < area)):
                fail(f"{fw}: area_low <= area_sqft <= area_high does not hold")
            lon, lat = _num(f, "lon", fw, -180, 180), _num(f, "lat", fw, -90, 90)
            if (lon is None) != (lat is None):
                fail(f"{fw}: lon and lat go together")
            if lon is not None:
                m = 0.002  # ~150 m around the parcel
                if not (p["min_lon"] - m <= lon <= p["max_lon"] + m and p["min_lat"] - m <= lat <= p["max_lat"] + m):
                    fail(f"{fw}: lon/lat {lon},{lat} is not on or near parcel {pid}")
            view = f.get("view", 0)
            if not isinstance(view, int) or isinstance(view, bool) or view < 0:
                fail(f"{fw}: view must be a non-negative integer")
            if views is not None and view not in views.get(pid, set()):
                fail(f"{fw}: parcel {pid} has no photo view {view}")
            shape = f.get("shape")
            shape_txt = json.dumps(_fractions(shape, fw, "shape"), separators=(",", ":")) if shape is not None else None
            check, text = record_check(kind, rec)
            findings.append((f"{pid}-{j}", pid, kind, label.strip(), level, fsum, fconf, area, lo, hi, lon, lat,
                             view, shape_txt, check, text))  # fmt: skip
            levels.append(level)
            if kind not in kinds:
                kinds.append(kind)
            if area is not None:
                areas.append(area)
        if status == "changed" and "likely" not in levels:
            fail(f"{w}: status changed needs at least one likely finding")
        if status == "unsure" and (not levels or "likely" in levels):
            fail(f"{w}: status unsure needs findings, all possible")
        if status in ("none", "not_checked") and levels:
            fail(f"{w}: status {status} cannot have findings")
        score = conf * (1.0 if status == "changed" else 0.6 if status == "unsure" else 0.0)
        results.append((pid, status, summary, conf, round(score, 4), round(sum(areas), 1) if areas else None,
                        json.dumps(kinds), len(fs), method))  # fmt: skip
    return results, findings, (methods.most_common(1)[0][0] if methods else None)


# ---- build -----------------------------------------------------------------------------------------------------------


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build(args: argparse.Namespace) -> None:
    out: Path = args.out
    if (out / "assessor.sqlite").exists() and not args.force:
        fail(f"{out} already holds a release; releases are never overwritten (use a new folder, or --force)")
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "assessor.sqlite.part"
    tmp.unlink(missing_ok=True)

    print("reading parcels and records ...", flush=True)
    parcels = gpd.read_parquet(args.base / "parcels.parquet", columns=["LOC_ID", "geometry", "town_id", "town"])
    if parcels.crs is None or parcels.crs.to_epsg() != 6348:
        fail(f"parcels.parquet must be EPSG:6348, is {parcels.crs}")
    if parcels.LOC_ID.isna().any() or parcels.LOC_ID.duplicated().any():
        fail("parcels.parquet has empty or duplicate LOC_ID")
    cols = ["LOC_ID", "BLDG_VAL", "LAND_VAL", "OTHER_VAL", "TOTAL_VAL", "FY", "USE_CODE", "USE_DESC", "SITE_ADDR",
            "ADDR_NUM", "FULL_STR", "LOCATION", "CITY", "ZIP", "YEAR_BUILT", "BLD_AREA", "UNITS", "RES_AREA", "STYLE",
            "STORIES", "town_id"]  # fmt: skip
    records = pd.read_parquet(args.base / "records.parquet", columns=cols)
    known = set(parcels.LOC_ID)
    no_id = int(records.LOC_ID.isna().sum())
    orphan = int((~records.LOC_ID.isin(known) & records.LOC_ID.notna()).sum())
    records = records[records.LOC_ID.isin(known)]
    print(f"  {len(parcels):,} parcels, {len(records):,} records on them "
          f"({no_id} records without LOC_ID and {orphan} on no parcel are skipped)", flush=True)  # fmt: skip
    by_parcel: dict[str, list[dict]] = defaultdict(list)
    for r in records.to_dict("records"):
        by_parcel[r["LOC_ID"]].append(r)

    print("geometry ...", flush=True)
    parcels["area_sqft"] = parcels.geometry.area * SQFT_PER_M2
    simple = parcels.geometry.simplify(0.05, preserve_topology=True)
    rep = parcels.geometry.representative_point()
    wgs = gpd.GeoSeries(simple, crs=6348).to_crs(4326)
    rep_wgs = gpd.GeoSeries(rep, crs=6348).to_crs(4326)
    bounds = wgs.bounds

    def gj(geom: Any) -> str:
        g = geom.__geo_interface__

        def r(c: Any) -> Any:
            return [r(x) for x in c] if isinstance(c[0], list | tuple) else [round(c[0], 7), round(c[1], 7)]

        return json.dumps({"type": g["type"], "coordinates": r(g["coordinates"])}, separators=(",", ":"))

    print("parcels and addresses ...", flush=True)
    prow: list[tuple] = []
    arow: list[tuple] = []
    pinfo: dict[str, dict] = {}
    zip_votes: dict[str, Counter] = defaultdict(Counter)
    for i, p in enumerate(parcels.itertuples(index=False)):
        pid, tid, town = p.LOC_ID, int(p.town_id), str(p.town)
        recs = by_parcel.get(pid, [])
        vals = summarise(recs) if recs else {"records": 0}
        display, village, rows = addresses_of(pid, tid, town.upper(), recs)
        for r in recs:
            z = _str(r.get("ZIP"))
            if z and re.fullmatch(r"\d{5}", z):
                zip_votes[z][(tid, village.upper() if village else None)] += 1
        b = bounds.iloc[i]
        info = {"town_id": tid, "min_lon": b.minx, "min_lat": b.miny, "max_lon": b.maxx, "max_lat": b.maxy,
                **{k: vals.get(k) for k in ("fy", "records", "year_built", "bld_area", "bldg_val", "other_val")}}  # fmt: skip
        pinfo[pid] = info
        pt = rep_wgs.iloc[i]
        prow.append((pid, tid, town, village, display, round(pt.x, 7), round(pt.y, 7), b.minx, b.miny, b.maxx, b.maxy,
                     round(float(p.area_sqft), 1), gj(wgs.iloc[i]), vals.get("use_code"), vals.get("use_desc"),
                     vals.get("fy"), vals.get("year_built"), vals.get("bld_area"), vals.get("res_area"),
                     vals.get("stories"), vals.get("style"), vals.get("units"), vals.get("bldg_val"),
                     vals.get("land_val"), vals.get("other_val"), vals.get("total_val"), vals["records"]))  # fmt: skip
        arow += rows

    packs: dict[str, int] = {}
    if args.photos:
        if not args.packs:
            fail("--photos needs --packs (the folder of photos-*.pack files)")
        for f in sorted(Path(args.packs).glob("photos-*.pack")):
            packs[f.name] = f.stat().st_size
    photo_rows = validate_photos(args.photos, set(pinfo), packs) if args.photos else []
    views: dict[str, set[int]] | None = None
    if args.photos:
        views = defaultdict(set)
        for r in photo_rows:
            views[r[0]].add(r[1])
    result_rows, finding_rows, method = (
        validate_results(args.results, pinfo, views) if args.results else ([], [], None)
    )
    have = {r[0] for r in result_rows}
    for pid in pinfo:
        if pid not in have:
            result_rows.append((pid, "not_checked", "Not checked yet.", 0.0, 0.0, None, "[]", 0, method or ""))

    print("writing sqlite ...", flush=True)
    con = sqlite3.connect(tmp)
    con.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF; PRAGMA page_size = 8192;")
    con.executescript(SCHEMA)
    status_by = {r[0]: r[1] for r in result_rows}
    towns = parcels.groupby("town_id").town.first().to_dict()
    for tid, name in sorted(towns.items()):
        mine = [pid for pid, inf in pinfo.items() if inf["town_id"] == tid]
        fys = Counter(pinfo[p]["fy"] for p in mine if pinfo[p]["fy"])
        st = Counter(status_by[p] for p in mine)
        bb = bounds[parcels.town_id == tid]
        con.execute("INSERT INTO town VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (int(tid), name, fys.most_common(1)[0][0] if fys else None, len(mine),
                     st["changed"] + st["unsure"] + st["none"], st["changed"], st["unsure"],
                     float(bb.minx.min()), float(bb.miny.min()), float(bb.maxx.max()), float(bb.maxy.max())))  # fmt: skip
    con.executemany(f"INSERT INTO parcel VALUES ({','.join('?' * 27)})", prow)
    con.executemany("INSERT INTO address VALUES (?,?,?,?,?,?,?,?,?)", arow)
    con.executemany(f"INSERT INTO photo VALUES ({','.join('?' * 17)})", photo_rows)
    con.executemany("INSERT INTO result VALUES (?,?,?,?,?,?,?,?,?)", result_rows)
    con.executemany(f"INSERT INTO finding VALUES ({','.join('?' * 16)})", finding_rows)
    con.execute("INSERT INTO parcel_rtree SELECT rowid, min_lon, max_lon, min_lat, max_lat FROM parcel")
    aliases: dict[str, dict] = {}
    for name, (tid, village) in ALIASES.items():
        aliases[name] = {"town_id": tid, "village": village_name(village) if village else None}
    for code, village in DENNIS_CODES.items():
        aliases[code] = {"town_id": DENNIS, "village": village_name(village)}
    for z, votes in sorted(zip_votes.items()):
        (tid, village), n = votes.most_common(1)[0]
        if n >= 5 and n >= 0.8 * sum(votes.values()):
            aliases[z] = {"town_id": tid, "village": village_name(village) if village else None}
    release = args.release or f"dev-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    meta = {
        "release": release, "before_year": BEFORE_YEAR, "after_year": AFTER_YEAR, "method": method or "",
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "schema_version": SCHEMA_VERSION,
        "attribution": ATTRIBUTION, "place_aliases": aliases,
    }  # fmt: skip
    con.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in meta.items()])
    con.executescript(INDEXES)
    con.commit()
    con.execute("ANALYZE")
    con.commit()
    con.execute("VACUUM")
    con.close()
    tmp.rename(out / "assessor.sqlite")

    files = [out / "assessor.sqlite"]
    for name in sorted(packs):
        if args.photos_folder:  # the packs stay in the folder that all releases share
            files.append(Path(args.packs) / name)
            continue
        dst = out / name
        if not dst.exists() or dst.stat().st_size != packs[name]:
            shutil.copy2(Path(args.packs) / name, dst)
        files.append(dst)
    with ThreadPoolExecutor(16) as ex:
        sums = list(ex.map(sha256, files))
    manifest = {
        "release": release, "built_at": meta["built_at"], "schema_version": SCHEMA_VERSION,
        "files": [{"name": f.name, "size": f.stat().st_size, "sha256": d} for f, d in zip(files, sums, strict=True)],
    }  # fmt: skip
    if args.photos_folder:
        manifest["photos_folder"] = args.photos_folder
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    st = Counter(r[1] for r in result_rows)
    print(f"release {release}: {len(prow):,} parcels, {len(arow):,} address rows, {len(photo_rows):,} photo views, "
          f"{len(finding_rows):,} findings, status {dict(st)}; {out / 'assessor.sqlite'} "
          f"{(out / 'assessor.sqlite').stat().st_size / 1e6:.1f} MB", flush=True)  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--results", type=Path)
    ap.add_argument("--photos", type=Path)
    ap.add_argument("--packs", type=Path)
    ap.add_argument("--photos-folder", help="name of the folder NEXT TO the release that holds the packs for all "
                    "releases (e.g. photos-v1); without it the packs are copied into the release")  # fmt: skip
    ap.add_argument("--release")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if args.photos_folder and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.photos_folder):
        ap.error("--photos-folder must be one plain folder name")
    try:
        build(args)
    except BuildError as e:
        sys.exit(f"build_release: {e}")


if __name__ == "__main__":
    main()
