"""Close-up pairs around candidate changes, for the second look (verify.py) and for checking by eye.

    python crops.py <candidates.jsonl> <out dir>      rows: {"id", "parcel_id", "view", "box": [l, t, r, b] in 0..1000}
    -> <out>/<id>_0_{a,b}.jpg  the close-up (2.2 times the candidate, 16 to 60 m), 2023 at 15 cm, 2025 at 7.5 cm
       <out>/<id>_1_{a,b}.jpg  the wider surroundings with the close-up's frame in white
       <out>/views.jsonl       one row per close-up ("bounds" = its ground in EPSG:6348), read by presign.py
"""

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2

import photos
from export_views import views
from sheets import draw, parcels, structures

PX, WIDE_PX, SCALE, MIN_M, MAX_M = 840, 560, 2.2, 16.0, 60.0


def one(job) -> list[dict]:
    c, out = job
    w = photos.snap(views(c["parcel_id"])[c["view"]])
    side = w[2] - w[0]
    l, t, r, b = (x / 1000 * side for x in c["box"])
    cx, cy = w[0] + (l + r) / 2, w[3] - (t + b) / 2
    h = min(max(max(r - l, b - t) * SCALE, MIN_M), MAX_M) / 2
    near = photos.snap((cx - h, cy - h, cx + h, cy + h))
    g = parcels().geometry.loc[c["parcel_id"]]
    rows = []
    wh = min(max(3.2 * h, 25.0), 75.0)
    for k, (bounds, px) in enumerate(((near, PX), (photos.snap((cx - wh, cy - wh, cx + wh, cy + wh)), WIDE_PX))):
        a, n, _ = photos.pair_rgb(bounds, px)
        for tag, img in (("a", a), ("b", n)):
            img = draw(img.copy(), g, bounds, width=2)
            if k:
                s = px / (bounds[2] - bounds[0])
                p = [round((near[0] - bounds[0]) * s), round((bounds[3] - near[3]) * s)]
                q = [round((near[2] - bounds[0]) * s), round((bounds[3] - near[1]) * s)]
                cv2.rectangle(img, p, q, (255, 255, 255), 2)
            cv2.imwrite(f"{out}/{c['id']}_{k}_{tag}.jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR),
                        [cv2.IMWRITE_JPEG_QUALITY, 88])  # fmt: skip
        rows.append({"parcel_id": c["id"], "view": k, "bounds": [round(x, 2) for x in bounds], "px": px,
                     "loc": c["parcel_id"], "loc_view": c["view"], "cand": c})  # fmt: skip
    return rows


def main(cands: str, out: str) -> None:
    Path(out).mkdir(parents=True, exist_ok=True)
    cs = [json.loads(x) for x in open(cands)]
    if len({c["id"] for c in cs}) != len(cs):
        raise SystemExit("candidate ids are not unique")
    parcels(), structures()
    with ProcessPoolExecutor(60) as ex, open(f"{out}/views.jsonl", "w") as f:
        for rows in ex.map(one, [(c, out) for c in cs], chunksize=8):
            for r in rows:
                f.write(json.dumps(r) + "\n")
    print(len(cs), "candidates")


if __name__ == "__main__":
    main(*sys.argv[1:3])
