"""Pictures for labelling: one file per view, 2023 left and 2025 right, the parcel line, and a scale of 0 to 1000 along
the edges of each photo (so that a labeller can write down where something is).

    python label_pairs.py <items.txt: "LOC_ID view" per line> <out dir>   ->  <LOC_ID>_<view>.jpg, items.jsonl
"""

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import photos
from export_views import views
from sheets import draw, parcels, structures

PX, M = 900, 26


def frame(img: np.ndarray, title: str) -> np.ndarray:
    c = np.full((PX + 2 * M, PX + 2 * M, 3), 24, np.uint8)
    c[M : M + PX, M : M + PX] = img
    for k in range(0, 1001, 100):
        p = M + round(k * PX / 1000)
        for a, b in (((p, M - 6), (p, M)), ((M - 6, p), (M, p))):
            cv2.line(c, a, b, (255, 255, 255), 1)
        if k % 200 == 0:
            cv2.putText(c, str(k), (p - 10, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (255, 255, 255), 1, cv2.LINE_AA)
            if k:
                cv2.putText(c, str(k), (0, p + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.3, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(c, title, (M, PX + 2 * M - 7), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return c


def one(job) -> dict:
    loc, v, out = job
    w = photos.snap(views(loc)[v])
    a, b, _ = photos.pair_rgb(w, PX)
    g = parcels().geometry.loc[loc]
    side = w[2] - w[0]
    t = f"{side:.0f} m / {side * 3.28084:.0f} ft wide, {loc} view {v}"
    img = np.hstack([frame(draw(a, g, w, width=1), "2023  " + t), frame(draw(b, g, w, width=1), "2025  " + t)])
    cv2.imwrite(f"{out}/{loc}_{v}.jpg", cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])
    return {"parcel_id": loc, "view": v, "width_m": round(side, 2), "bounds": [round(x, 2) for x in w]}


def main(items: str, out: str) -> None:
    Path(out).mkdir(parents=True, exist_ok=True)
    jobs = [(x.split()[0], int(x.split()[1]), out) for x in Path(items).read_text().splitlines() if x.strip()]
    parcels(), structures()
    with ProcessPoolExecutor(48) as ex, open(f"{out}/items.jsonl", "w") as f:
        for r in ex.map(one, jobs, chunksize=4):
            f.write(json.dumps(r) + "\n")
    print(len(jobs), "pictures")


if __name__ == "__main__":
    main(*sys.argv[1:3])
