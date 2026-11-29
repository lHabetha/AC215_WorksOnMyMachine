"""Views of parcels, written as aligned before/after pictures (one pair per view) for labelling, models and the app.

A normal parcel has one view. A large one (over 150 m) has up to MAX_VIEWS views of 120 m around its buildings, the
largest first; a large lot without any building gets one view of its middle.

    python export_views.py <ids.txt> <out dir> [--outline] [--px 896] [--fine]   (--fine: 2025 from its 7.5 cm photo)

Writes <out>/<LOC_ID>_<view>_{a,b}.jpg (a = 2023, b = 2025; --outline draws the parcel line) and <out>/views.jsonl.
Without --px the pictures stay at the photos' 15 cm, and <LOC_ID>_<view>_{a,b}n.png hold the near infrared band.
"""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import box

import photos
from sheets import MAX_M, MIN_M, PAD_M, draw, parcels, structures

VIEW_M, MAX_VIEWS = 120.0, 8


def views(loc: str) -> list[tuple[float, float, float, float]]:
    g = parcels().geometry.loc[loc]
    l, b, r, t = g.bounds
    side = max(r - l, t - b) + 2 * PAD_M
    if side <= MAX_M:
        h, cx, cy = max(side, MIN_M) / 2, (l + r) / 2, (b + t) / 2
        return [(cx - h, cy - h, cx + h, cy + h)]
    s = structures()
    hit = s.iloc[s.sindex.query(g, predicate="intersects")]
    inside = hit[hit.geometry.intersection(g).area > 8]
    left = sorted(inside.geometry, key=lambda x: -x.area)
    out, h = [], VIEW_M / 2
    while left and len(out) < MAX_VIEWS:
        c = left[0].centroid
        w = box(c.x - h, c.y - h, c.x + h, c.y + h)
        near = [x for x in left if w.contains(x.centroid)]
        if near:  # centre the view on what it will hold
            xs, ys = [x.centroid.x for x in near], [x.centroid.y for x in near]
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            w2 = box(cx - h, cy - h, cx + h, cy + h)
            if sum(w2.contains(x.centroid) for x in near) == len(near):
                w = w2
        out.append(w.bounds)
        left = [x for x in left[1:] if not w.contains(x.centroid)]
    if not out:
        p = g.representative_point()
        out = [(p.x - h, p.y - h, p.x + h, p.y + h)]
    return out


def rings(geom, bounds) -> list[list[list[float]]]:
    """The parcel's rings in picture fractions (x right, y down)."""
    l, b, r, t = bounds
    out = []
    for poly in getattr(geom, "geoms", [geom]):
        if poly.geom_type == "Polygon":
            for ring in [poly.exterior, *poly.interiors]:
                xy = np.array(ring.simplify(0.1).coords)[:, :2]
                out.append([[round((x - l) / (r - l), 5), round((t - y) / (t - b), 5)] for x, y in xy])
    return out


def one(job) -> list[dict]:
    loc, out, outline, px, fine = job
    rows = []
    for v, w in enumerate(views(loc)):
        w = photos.snap(w)
        old, new, sh = photos.pair(w)
        if not old[..., :3].any() or not new[..., :3].any():
            rows.append({"parcel_id": loc, "view": v, "error": "no photo"})
            continue
        blank = float(max((old[..., :3].max(-1) == 0).mean(), (new[..., :3].max(-1) == 0).mean()))
        if fine:
            old, new, sh = photos.pair_rgb(w, px)
        for tag, a in (("a", old), ("b", new)):
            img = np.ascontiguousarray(a[..., :3])
            if px:
                img = cv2.resize(img, (px, px), interpolation=cv2.INTER_AREA if img.shape[0] > px else cv2.INTER_CUBIC)
            if outline:
                img = draw(img.copy(), parcels().geometry.loc[loc], w)
            cv2.imwrite(f"{out}/{loc}_{v}_{tag}.jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR),
                        [cv2.IMWRITE_JPEG_QUALITY, 86 if px else 95])  # fmt: skip
            if not px:
                cv2.imwrite(f"{out}/{loc}_{v}_{tag}n.png", a[..., 3])
        rows.append({"parcel_id": loc, "view": v, "bounds": [round(x, 2) for x in w], "px": px or old.shape[0],
                     "m_per_px": round((w[2] - w[0]) / (px or old.shape[0]), 4), "blank": round(blank, 4),
                     "shift_m": [round(float(x), 3) for x in sh],
                     "outline": rings(parcels().geometry.loc[loc], w)})  # fmt: skip
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids")
    ap.add_argument("out")
    ap.add_argument("--outline", action="store_true")
    ap.add_argument("--px", type=int, default=0)
    ap.add_argument("--fine", action="store_true")
    a = ap.parse_args()
    if a.fine and not a.px:
        ap.error("--fine needs --px")
    Path(a.out).mkdir(parents=True, exist_ok=True)
    locs = Path(a.ids).read_text().split()
    parcels(), structures()  # loaded once, shared by the forked workers
    n = bad = 0
    with ProcessPoolExecutor(60) as ex, open(f"{a.out}/views.jsonl", "w") as f:
        for rows in ex.map(one, [(x, a.out, a.outline, a.px, a.fine) for x in locs], chunksize=8):
            for r in rows:
                n, bad = n + 1, bad + ("error" in r)
                f.write(json.dumps(r) + "\n")
    print(f"{len(locs)} parcels, {n} views, {bad} without a photo")


if __name__ == "__main__":
    main()
