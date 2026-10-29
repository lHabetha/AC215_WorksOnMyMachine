"""New roads since 2017: which OSM road segments in New England run through cells that changed (plan §6.7).

    uv run python -m multiyear_ne.roads        # needs $OSM_DSN and the NLCD truth of multiyear_ne.nlcd

At 40 m a new street is not visible on its own (8-12 m of pavement in a 40 m cell); what changes is the cell it runs
through. So the unit here is the OSM road segment (one way, as mapped today), not the cell:

1. **Segments:** OSM ways with highway = motorway, trunk, primary, secondary, tertiary (each with its `_link`),
   unclassified, residential, service, track or construction, assigned to a state by bbox centre (as the forest
   seeds). Ways with `tiger:*` tags came in with the 2007-2008 TIGER import, so the road (or a paper street) is older
   than 2017; they are the control group. `start_date` / `opening_date` from 2017 on are the only dated new roads
   in OSM and are listed.
2. **Cells:** the 40 m cells a segment crosses (points every 10 m along it, in the UTM zone of its centroid; near the
   zone 18/19 edge also the other zone, D14), looked up in the 2025 index.
3. **Per cell:** cos(v_2017, v_2025), and the Annual NLCD class in 2017 and 2025 (multiyear_ne.nlcd).
4. **Per segment:** share of cells changed (cos < 0.90, and < 0.85), share undeveloped in NLCD 2017 (not 21-24),
   `new_emb` = share changed (< 0.90) and undeveloped in 2017, `new_nlcd` = share undeveloped in 2017 and developed
   (21-24) in 2025. A segment of at least 3 cells is a **candidate new road** when new_emb >= 0.5, and **new by
   NLCD** when new_nlcd >= 0.5. The 0.90 line is where logging becomes visible on NAIP (drift gallery); both rules
   are [decision] for this check, not a spec.

Writes $EG_WORK/roads-<run_id>.json (counts and km per class, agreement with NLCD, TIGER control, dated roads),
roads-segments-<run_id>.parquet (one row per segment, no geometry) and roads-samples-<run_id>.json (input of
multiyear_ne.gallery: NAIP 2016 before, 2023 after, at each segment's most changed cell). OSM data (c) OpenStreetMap
contributors (ODbL); NLCD is USGS, public domain.
"""

import argparse
import json
import os

import numpy as np
import pandas as pd
import psycopg
import shapely
from pyproj import Transformer

from earthgrep.aef import decode
from earthgrep.grid import E0, Cell, pack
from earthgrep.runlog import get_logger, run
from multiyear_ne import nlcd
from multiyear_ne.change import CHUNK
from multiyear_ne.layers import NE, WORK, Shard
from multiyear_ne.sample_pairs import centre_lonlat
from multiyear_ne.truth import LEVEL_M

log = get_logger("multiyear-ne")

CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "service", "track")
HIGHWAY = [*CLASSES, *(f"{c}_link" for c in CLASSES[:5]), "construction"]
A, B = 2017, 2025
CHG, CHG_STRICT = 0.90, 0.85
SHARE, MIN_CELLS = 0.5, 3
STEP_M = 10.0
DEVELOPED = (21, 22, 23, 24)
ZONE_EDGE_LON = -72.0  # UTM zones 18 | 19

ROAD_SQL = """
SELECT l.osm_id, l.tags ->> 'highway' AS highway,
       EXISTS (SELECT 1 FROM jsonb_object_keys(l.tags) k WHERE k LIKE 'tiger:%%') AS tiger,
       COALESCE(l.tags ->> 'opening_date', l.tags ->> 'start_date') AS date, ST_AsBinary(l.geom) AS wkb
FROM osm_lines l, regions r
WHERE r.id = %(region)s AND l.tags ->> 'highway' = ANY(%(highway)s) AND l.geom && r.geom
  AND ST_Intersects(r.geom, ST_Point((ST_XMin(l.geom) + ST_XMax(l.geom)) / 2,
                                     (ST_YMin(l.geom) + ST_YMax(l.geom)) / 2, 4326))
"""


def segments() -> pd.DataFrame:
    rows = []
    with psycopg.connect(os.environ["OSM_DSN"]) as con:
        for region in NE:
            got = con.execute(ROAD_SQL, {"region": region, "highway": HIGHWAY}).fetchall()
            rows += [(region, *r) for r in got]
            log.info("osm roads", extra={"region": region, "ways": len(got)})
    df = pd.DataFrame(rows, columns=["region", "osm_id", "highway", "tiger", "date", "wkb"])
    df = df.drop_duplicates("osm_id", ignore_index=True)
    df["cls"] = df["highway"].str.removesuffix("_link")
    df["geometry"] = shapely.from_wkb([bytes(w) for w in df.pop("wkb")])
    return df


def zone_ids(x: np.ndarray, y: np.ndarray, zone: int) -> np.ndarray:
    """40 m cell ids of UTM points (D6 grid, northern hemisphere)."""
    col = np.floor((x - E0) / LEVEL_M).astype(np.int64)
    row = np.floor(y / LEVEL_M).astype(np.int64)
    head = np.int64(pack(Cell(zone, False, LEVEL_M, 0, 0)))
    return (head | (row << 24) | col).astype(np.uint64)


def segment_cells(geoms: np.ndarray, lookup: CellTable) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(segment index, cell position in `lookup`, length in m) for WGS84 lines: unique (segment, cell) pairs."""
    lon = shapely.get_coordinates(shapely.centroid(geoms))[:, 0]
    zone = ((lon + 180) // 6).astype(int) + 1
    seg_all, pos_all = [], []
    length = np.zeros(len(geoms))
    for z in np.unique(zone):
        sel = np.flatnonzero(zone == z)
        others = [z - 1, z + 1]
        to_utm = {k: Transformer.from_crs(4326, 32600 + k, always_xy=True) for k in (z, *others)}
        g = shapely.transform(geoms[sel], lambda xy, t=to_utm[z]: np.column_stack(t.transform(xy[:, 0], xy[:, 1])))
        length[sel] = shapely.length(g)
        xy, idx = shapely.get_coordinates(shapely.segmentize(g, STEP_M), return_index=True)
        found = lookup.find(zone_ids(xy[:, 0], xy[:, 1], z))
        near = np.flatnonzero((found < 0) & (np.abs(lon[sel][idx] - ZONE_EDGE_LON) < 0.5))
        if len(near):  # D14: near the zone edge the build may hold the place under the other zone
            wlon, wlat = Transformer.from_crs(32600 + z, 4326, always_xy=True).transform(xy[near, 0], xy[near, 1])
            for k in others:
                ox, oy = to_utm[k].transform(wlon, wlat)
                hit = lookup.find(zone_ids(np.asarray(ox), np.asarray(oy), k))
                fill = (found[near] < 0) & (hit >= 0)
                found[near[fill]] = hit[fill]
        ok = found >= 0
        seg_all.append(sel[idx[ok]])
        pos_all.append(found[ok])
    seg, pos = np.concatenate(seg_all), np.concatenate(pos_all)
    order = np.lexsort((pos, seg))
    seg, pos = seg[order], pos[order]
    keep = np.ones(len(seg), bool)
    keep[1:] = (seg[1:] != seg[:-1]) | (pos[1:] != pos[:-1])
    return seg[keep], pos[keep], length


class CellTable:
    """Every New England cell: sorted ids with cos(v_A, v_B), NLCD class in A and B, region index."""

    def __init__(self) -> None:
        parts = []
        for r, region in enumerate(NE):
            ids, vb = Shard(B, region).sorted()
            a_ids, va = Shard(A, region).sorted()
            if not np.array_equal(a_ids, ids):
                raise SystemExit(f"{region}: cell ids differ between {A} and {B}; run multiyear_ne.check")
            cos = np.empty(len(ids), np.float32)
            for i in range(0, len(ids), CHUNK):
                cos[i : i + CHUNK] = np.einsum("ij,ij->i", decode(va[i : i + CHUNK]), decode(vb[i : i + CHUNK]))
            del va, vb
            n_ = np.load(nlcd.OUT / f"{region}.npz")
            if not np.array_equal(n_["ids"], ids):
                raise SystemExit(f"{region}: NLCD truth ids differ from the index; rerun multiyear_ne.nlcd truth")
            cls = n_["cls"]
            parts.append((ids, cos, cls[:, A - 2017], cls[:, B - 2017], np.full(len(ids), r, np.int8)))
            log.info("cells", extra={"region": region, "cells": len(ids), "changed": float((cos < CHG).mean())})
        ids = np.concatenate([p[0] for p in parts])
        order = np.argsort(ids, kind="stable")
        self.ids = ids[order]
        self.cos, self.cls_a, self.cls_b, self.reg = (np.concatenate([p[k] for p in parts])[order] for k in range(1, 5))

    def find(self, q: np.ndarray) -> np.ndarray:
        """Position of each id in the table, -1 where absent."""
        pos = np.minimum(np.searchsorted(self.ids, q), len(self.ids) - 1)
        return np.where(self.ids[pos] == q, pos, -1)


def per_segment(seg: np.ndarray, pos: np.ndarray, n_seg: int, t: CellTable) -> pd.DataFrame:
    cos = t.cos[pos]
    undev = ~np.isin(t.cls_a[pos], DEVELOPED)
    dev_b = np.isin(t.cls_b[pos], DEVELOPED)
    cols = {
        "n": np.ones(len(seg)),
        "chg": cos < CHG,
        "chg_strict": cos < CHG_STRICT,
        "undev_a": undev,
        "new_emb": (cos < CHG) & undev,
        "new_nlcd": undev & dev_b,
    }
    out = pd.DataFrame({k: np.bincount(seg, v.astype(np.float64), n_seg) for k, v in cols.items()})
    n = np.maximum(out["n"].to_numpy(), 1)
    for k in cols:
        if k != "n":
            out[k] = out[k] / n
    # the most changed cell of each segment, for the NAIP chip
    order = np.lexsort((cos, seg))
    first = np.ones(len(order), bool)
    first[1:] = seg[order][1:] != seg[order][:-1]
    best = np.full(n_seg, -1, np.int64)
    best[seg[order][first]] = pos[order][first]
    out["min_cos"] = np.where(best >= 0, t.cos[np.maximum(best, 0)], np.nan)
    out["cell"] = np.where(best >= 0, t.ids[np.maximum(best, 0)], 0).astype(np.uint64)
    return out


def summary(df: pd.DataFrame) -> dict:
    ok = df["n"] >= MIN_CELLS
    df = df.assign(cand=ok & (df["new_emb"] >= SHARE), nlcd_new=ok & (df["new_nlcd"] >= SHARE))
    res = {}
    for cls, g in [*df.groupby("cls"), ("all", df)]:
        km = g["length_m"].sum() / 1e3
        both = g["cand"] & g["nlcd_new"]
        res[cls] = {
            "segments": len(g),
            "km": km,
            "tiger_share": float(g["tiger"].mean()),
            "candidates": int(g["cand"].sum()),
            "candidates_km": g.loc[g["cand"], "length_m"].sum() / 1e3,
            "nlcd_new": int(g["nlcd_new"].sum()),
            "nlcd_new_km": g.loc[g["nlcd_new"], "length_m"].sum() / 1e3,
            "both": int(both.sum()),
            "precision_vs_nlcd": float(both.sum() / max(1, g["cand"].sum())),
            "recall_vs_nlcd": float(both.sum() / max(1, g["nlcd_new"].sum())),
            "candidate_rate_tiger": float(g.loc[g["tiger"], "cand"].mean()) if g["tiger"].any() else None,
            "candidate_rate_non_tiger": float(g.loc[~g["tiger"], "cand"].mean()) if (~g["tiger"]).any() else None,
            "tiger_share_of_candidates": float(g.loc[g["cand"], "tiger"].mean()) if g["cand"].any() else None,
            "nlcd_dev_a_share_tiger": float(1 - g.loc[g["tiger"], "undev_a"].mean()) if g["tiger"].any() else None,
        }
    return res


def samples(df: pd.DataFrame, run_id: str, rng: np.random.Generator) -> dict:
    ok = df["n"] >= MIN_CELLS
    cand = ok & (df["new_emb"] >= SHARE)
    big = df["cls"].isin(CLASSES[:5])
    groups = [
        (
            "Candidates: residential and unclassified",
            cand & df["cls"].isin(["residential", "unclassified"]) & ~df["tiger"],
            10,
        ),
        ("Candidates: service roads", cand & (df["cls"] == "service") & ~df["tiger"], 8),
        ("Candidates: tracks", cand & (df["cls"] == "track") & ~df["tiger"], 6),
        ("Candidates: tertiary and above", cand & big, 8),
        ("Candidates on TIGER roads (in OSM since 2007-2008)", cand & df["tiger"] & ~big, 8),
        ("Not candidates: random non-TIGER residential", ok & ~cand & (df["cls"] == "residential") & ~df["tiger"], 6),
    ]
    bands = []
    for label, mask, k in groups:
        idx = np.flatnonzero(mask.to_numpy())
        pick = rng.choice(idx, min(k, len(idx)), replace=False) if len(idx) else []
        cells = []
        for i in pick:
            r = df.iloc[i]
            lon, lat = centre_lonlat(int(r["cell"]))
            cells.append(
                {
                    "id": int(r["cell"]),
                    "state": r["region"],
                    "cos": float(r["min_cos"]),
                    "lonlat": (lon, lat),
                    "tag": f"{r['highway']} {r['length_m']:.0f} m, new {r['new_emb']:.0%} (NLCD {r['new_nlcd']:.0%}), "
                    f"min cos {r['min_cos']:.2f}, way {r['osm_id']}",
                }
            )
        bands.append(
            {
                "label": label,
                "note": f"{len(cells)} of {len(idx):,} segments",
                "lo": 0,
                "hi": 0,
                "share": 0,
                "cells": cells,
            }
        )
    return {
        "run_id": run_id,
        "a": 2016,
        "b": 2023,
        "cells": len(df),
        "bands": bands,
        "page_title": "New Roads Since 2017",
        "title": "New roads since 2017: OSM road segments through changed cells",
        "lede": "Each card is one OSM road segment in New England, shown at its most changed 40 m cell (yellow square) "
        "on NAIP 2016 (left, before) and 2023 (right; nothing later, so roads built in 2024-2025 look unbuilt). A "
        f"candidate is a segment of at least {MIN_CELLS} cells where at least {SHARE:.0%} of its cells changed "
        f"between 2017 and 2025 (cosine < {CHG}) and were undeveloped in NLCD 2017. Tags: road class and length, the "
        "share of new cells by embedding and by NLCD, the lowest cosine on the segment, and the OSM way id.",
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    with run() as run_id:
        df = segments()
        t = CellTable()
        seg, pos, length = segment_cells(df["geometry"].to_numpy(), t)
        stats = per_segment(seg, pos, len(df), t)
        df = pd.concat([df.drop(columns="geometry"), stats], axis=1).assign(length_m=length)
        res = {
            "run_id": run_id,
            "years": [A, B],
            "rule": {"chg": CHG, "share": SHARE, "min_cells": MIN_CELLS, "step_m": STEP_M},
            "cells_looked_up": len(pos),
            "segments_without_cells": int((df["n"] == 0).sum()),
            "classes": summary(df),
        }
        y = pd.to_numeric(df["date"].str[:4], errors="coerce")
        dated = df[(y >= A) & (df["n"] >= 1)]
        res["dated_since_2017"] = [
            {k: (v.item() if hasattr(v, "item") else v) for k, v in r.items()}
            for r in dated[["osm_id", "highway", "date", "length_m", "n", "new_emb", "new_nlcd", "min_cos"]].to_dict(
                "records"
            )
        ]
        WORK.mkdir(parents=True, exist_ok=True)
        df.assign(cell=df["cell"].astype(np.int64)).to_parquet(WORK / f"roads-segments-{run_id}.parquet")
        (WORK / f"roads-samples-{run_id}.json").write_text(
            json.dumps(samples(df, run_id, np.random.default_rng(args.seed)), indent=1)
        )
        path = WORK / f"roads-{run_id}.json"
        path.write_text(json.dumps(res, indent=1, default=float))
        log.info("roads", extra={"segments": len(df), "candidates": res["classes"]["all"]["candidates"]})
        print(path)


if __name__ == "__main__":
    main()
