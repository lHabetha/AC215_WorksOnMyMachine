"""A tiny synthetic assessor release for tests and laptop runs: two towns, a dozen parcels on fictional streets, a few
results and findings, one photo pack. The tables are the real schema (earthgrep.assessor.schema) and the address rows
go through the real parser, so the store and the API see what a built release looks like.

    python -m earthgrep.assessor.synthetic OUT_DIR      # writes assessor.sqlite, photos-0.pack, manifest.json
"""

import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from earthgrep.assessor.address import parse_record, place_key, title_case
from earthgrep.assessor.records import Record, record_check
from earthgrep.assessor.schema import (
    AFTER_YEAR,
    ATTRIBUTION,
    BEFORE_YEAR,
    INDEXES,
    KIND_LABELS,
    SCHEMA,
    SCHEMA_VERSION,
)

RELEASE = "test-1"
TOWNS = {1: "Northtown", 2: "Southport"}
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # a JPEG header and end marker: enough for the byte checks

# (id, town_id, SITE_ADDR, ADDR_NUM, FULL_STR, LOCATION, village, fy, year_built, bldg_val, other_val, records)
PARCELS: list[tuple[Any, ...]] = [
    ("P_1", 1, "52 TESTING LANE, EASTVILLE", "52", "TESTING LANE", None, "EASTVILLE", 2027, 1978, 300000, 0, 1),
    ("P_2", 1, "60 TESTING LANE, EASTVILLE", "60", "TESTING LANE", None, "EASTVILLE", 2027, 2024, 500000, 9000, 1),
    ("P_3", 1, "7 SAINT EXAMPLE AVE, WESTBURY", "7", "SAINT EXAMPLE AVE", None, "WESTBURY", 2027, 1990, 0, 0, 1),
    (
        "P_4",
        1,
        "1090 MAIN ST./RTE 9Z(W.BURY.), WESTBURY",
        "1090",
        "MAIN ST./RTE 9Z(W.BURY.)",
        None,
        "WESTBURY",
        2026,
        1950,
        400000,
        2000,
        1,
    ),
    ("P_5", 1, "12 MCSAMPLE WAY, EASTVILLE", "12", "MCSAMPLE WAY", None, "EASTVILLE", 2027, 2001, 250000, 0, 3),
    ("P_6", 2, "446-U1 HARBOR ST", "446", "HARBOR ST", "U1", None, 2022, 1900, 200000, 0, 1),
    ("P_7", 2, "52 TESTING LN", "52", "TESTING LN", None, None, 2022, 1960, 210000, 0, 1),
    ("P_8", 2, "9 PHINNEY'S PATH SD", "9", "PHINNEY'S PATH SD", None, None, 2027, 1985, 220000, 500, 1),
    ("P_9", 2, "0 HARBOR ST REAR", "0", "HARBOR ST REAR", None, None, 2022, 0, 0, 0, 1),
    ("P_10", 2, "14-3-B FIRST AVE", "14", "FIRST AVE", "3-B", None, 2027, 1970, 100000, 0, 1),
]
CODES = {"SD": "SOUTH SIDE"}

# results: parcel -> (status, summary, confidence, [findings (kind, level, summary, conf, area, shape)])
RESULTS: dict[str, tuple[str, str, float, list[tuple[Any, ...]]]] = {
    "P_1": (
        "changed",
        "A new pool behind the house.",
        0.91,
        [
            (
                "pool",
                "likely",
                "In-ground pool, about 450 sq ft.",
                0.91,
                450.0,
                [[0.6, 0.6], [0.8, 0.6], [0.8, 0.8], [0.6, 0.8]],
            )
        ],
    ),
    "P_2": (
        "changed",
        "A new house and a shed.",
        0.85,
        [
            (
                "new_building",
                "likely",
                "New house on an empty lot.",
                0.85,
                2100.0,
                [[0.2, 0.2], [0.5, 0.2], [0.5, 0.5]],
            ),
            ("outbuilding", "possible", "Maybe a shed.", 0.4, 120.0, None),
        ],
    ),
    "P_3": ("unsure", "Maybe a deck.", 0.45, [("deck", "possible", "A new deck may be there.", 0.45, 200.0, None)]),
    "P_6": ("changed", "Solar panels on the roof.", 0.7, [("solar", "likely", "Roof panels.", 0.7, 300.0, None)]),
    "P_7": ("none", "No visible change.", 0.9, []),
    "P_8": ("changed", '=HYPERLINK("x") pool', 0.6, [("pool", "likely", "+pool", 0.6, 600.0, None)]),
}


def _square(i: int) -> tuple[list[list[float]], tuple[float, float, float, float]]:
    """A 0.001 degree square, parcels side by side along longitude -70.0 + i * 0.002."""
    x0, y0 = -70.0 + i * 0.002, 41.5
    ring = [[x0, y0], [x0 + 0.001, y0], [x0 + 0.001, y0 + 0.001], [x0, y0 + 0.001], [x0, y0]]
    return ring, (x0, y0, x0 + 0.001, y0 + 0.001)


def build(out: Path, release: str = RELEASE) -> Path:
    """Write the release into `out` (made if missing); returns the folder."""
    out.mkdir(parents=True, exist_ok=True)
    db = out / "assessor.sqlite"
    db.unlink(missing_ok=True)
    pack = out / "photos-0.pack"
    pack.write_bytes(JPEG * 4)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    for tid, name in TOWNS.items():
        mine = [p for p in PARCELS if p[1] == tid]
        st = [RESULTS[p[0]][0] for p in mine if p[0] in RESULTS]
        con.execute(
            "INSERT INTO town VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (tid, name, 2027, len(mine), len(st), st.count("changed"), st.count("unsure"), -70.1, 41.4, -69.9, 41.6),
        )
    for i, (pid, tid, site, num, full, loc, village, fy, yb, bv, ov, nrec) in enumerate(PARCELS):
        ring, (w, s, e, n) = _square(i)
        pa = parse_record(site, num, full, loc, CODES)
        assert pa is not None
        raw_village = village or pa.village
        vill = title_case(raw_village) if raw_village else None
        con.execute(
            f"INSERT INTO parcel VALUES ({','.join('?' * 27)})",
            (
                pid,
                tid,
                TOWNS[tid],
                vill,
                pa.display,
                (w + e) / 2,
                (s + n) / 2,
                w,
                s,
                e,
                n,
                10890.0,
                json.dumps({"type": "Polygon", "coordinates": [ring]}),
                "1010",
                "Single Family",
                fy,
                yb or None,
                1500,
                1400,
                1.5,
                "Cape",
                1,
                bv,
                200000,
                ov,
                bv + 200000 + ov,
                nrec,
            ),
        )
        for st_ in pa.streets:
            for num_ in pa.number.numbers if pa.number else (None,):
                con.execute(
                    "INSERT INTO address VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        num_,
                        pa.number.text if pa.number else None,
                        st_.display,
                        st_.key,
                        st_.core,
                        place_key(vill or TOWNS[tid]),
                        pa.unit,
                        pa.display,
                    ),
                )
        if pid in RESULTS:
            con.execute(
                f"INSERT INTO photo VALUES ({','.join('?' * 17)})",
                (
                    pid,
                    0,
                    "Whole lot",
                    400000.0,
                    4600000.0,
                    400060.0,
                    4600060.0,
                    400,
                    0.15,
                    json.dumps([[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]]),
                    "photos-0.pack",
                    0,
                    len(JPEG),
                    "photos-0.pack",
                    len(JPEG),
                    len(JPEG),
                    0.3,
                ),
            )
    for pid, (status, summary, conf, fs) in RESULTS.items():
        p = next(x for x in PARCELS if x[0] == pid)
        rec = Record(fy=p[7], records=p[11], year_built=p[8], bldg_val=p[9], other_val=p[10])
        kinds: list[str] = []
        for j, (kind, level, fsum, fconf, area, shape) in enumerate(fs):
            check, text = record_check(kind, rec)
            con.execute(
                f"INSERT INTO finding VALUES ({','.join('?' * 16)})",
                (
                    f"{pid}-{j}",
                    pid,
                    kind,
                    KIND_LABELS[kind],
                    level,
                    fsum,
                    fconf,
                    area,
                    area * 0.8,
                    area * 1.2,
                    None,
                    None,
                    0,
                    json.dumps(shape) if shape else None,
                    check,
                    text,
                ),
            )
            kinds.append(kind)
        area_sum = sum(f[4] for f in fs) or None
        con.execute(
            "INSERT INTO result VALUES (?,?,?,?,?,?,?,?,?)",
            (pid, status, summary, conf, conf, area_sum, json.dumps(kinds), len(fs), "synthetic-1"),
        )
    for p in PARCELS:
        if p[0] not in RESULTS:
            con.execute(
                "INSERT INTO result VALUES (?,?,?,?,?,?,?,?,?)",
                (p[0], "not_checked", "Not checked yet.", 0.0, 0.0, None, "[]", 0, ""),
            )
    con.execute("INSERT INTO parcel_rtree SELECT rowid, min_lon, max_lon, min_lat, max_lat FROM parcel")
    meta = {
        "release": release,
        "before_year": BEFORE_YEAR,
        "after_year": AFTER_YEAR,
        "method": "synthetic-1",
        "built_at": "2026-11-28T00:00:00Z",
        "schema_version": SCHEMA_VERSION,
        "attribution": ATTRIBUTION,
        "place_aliases": {
            "East Village": {"town_id": 1, "village": "Eastville"},
            "Harborside": {"town_id": 2, "village": None},
        },
    }
    con.executemany("INSERT INTO meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in meta.items()])
    con.executescript(INDEXES)
    con.commit()
    con.close()
    files = [db, pack]
    manifest = {
        "release": release,
        "built_at": meta["built_at"],
        "schema_version": SCHEMA_VERSION,
        "files": [
            {"name": f.name, "size": f.stat().st_size, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
            for f in files
        ],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
