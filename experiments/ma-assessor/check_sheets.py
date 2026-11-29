"""Contact sheets for the close-up check by a Claude agent that looks at pictures (no API): 3 candidates per sheet, each
row = close-up 2023 | close-up 2025 | surroundings 2023 | surroundings 2025, the property line in yellow, a scale of 0 to
1000 along the close-ups. The rows say the pointer's kind, never how sure the first look was.

    python check_sheets.py <candidates.jsonl> <out dir>   ->  sheet_0000.jpg ..., items.jsonl (sheet, row, id, bounds)
"""

import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import photos
from export_views import views
from sheets import draw, parcels, structures

NEAR, WIDE, M, PER = 470, 330, 18, 3
SCALE, MIN_M, MAX_M = 2.2, 16.0, 60.0


def tile(img: np.ndarray, ticks: bool) -> np.ndarray:
    n = img.shape[0]
    c = np.full((NEAR + M, n + M, 3), 20, np.uint8)
    c[M : M + n, M : M + n] = img
    if ticks:
        for k in range(0, 1001, 100):
            p = M + round(k * n / 1000)
            cv2.line(c, (p, M - 5), (p, M), (255, 255, 255), 1)
            cv2.line(c, (M - 5, p), (M, p), (255, 255, 255), 1)
            if k in (200, 400, 600, 800):
                cv2.putText(c, str(k), (p - 9, 10), cv2.FONT_HERSHEY_SIMPLEX, 0.3, (255, 255, 255), 1, cv2.LINE_AA)
    return c


def row(job) -> tuple[np.ndarray, dict]:
    k, c = job
    w = photos.snap(views(c["parcel_id"])[c["view"]])
    side = w[2] - w[0]
    l, t, r, b = (x / 1000 * side for x in c["box"])
    cx, cy = w[0] + (l + r) / 2, w[3] - (t + b) / 2
    h = min(max(max(r - l, b - t) * SCALE, MIN_M), MAX_M) / 2
    near = photos.snap((cx - h, cy - h, cx + h, cy + h))
    wh = min(max(3.0 * h, 25.0), 75.0)
    wide = photos.snap((cx - wh, cy - wh, cx + wh, cy + wh))
    g = parcels().geometry.loc[c["parcel_id"]]
    cells = []
    for bounds, px in ((near, NEAR), (wide, WIDE)):
        a, n, _ = photos.pair_rgb(bounds, px)
        for img in (a, n):
            img = draw(img.copy(), g, bounds, width=1)
            if px == WIDE:
                s = px / (bounds[2] - bounds[0])
                p = (round((near[0] - bounds[0]) * s), round((bounds[3] - near[3]) * s))
                q = (round((near[2] - bounds[0]) * s), round((bounds[3] - near[1]) * s))
                cv2.rectangle(img, p, q, (255, 255, 255), 1)
            cells.append(tile(img, px == NEAR))
    line = np.hstack(cells)
    bar = np.zeros((24, line.shape[1], 3), np.uint8)
    txt = (f"{k}   {c['id']}   pointer: {c['kind']}   close-up {near[2] - near[0]:.0f} m "
           f"({(near[2] - near[0]) * 3.28084:.0f} ft) wide   |  2023, 2025, then wider 2023, 2025")  # fmt: skip
    cv2.putText(bar, txt, (6, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return np.vstack([bar, line]), {"id": c["id"], "cand": c, "bounds": [round(x, 2) for x in near]}


def main(cands: str, out: str) -> None:
    Path(out).mkdir(parents=True, exist_ok=True)
    cs = [json.loads(x) for x in open(cands)]
    random.Random(5).shuffle(cs)
    parcels(), structures()
    with ProcessPoolExecutor(56) as ex, open(f"{out}/items.jsonl", "w") as f:
        rows = ex.map(row, [(i % PER + 1, c) for i, c in enumerate(cs)], chunksize=6)
        part: list[np.ndarray] = []
        no = 0
        for i, (img, info) in enumerate(rows):
            f.write(json.dumps({**info, "sheet": f"sheet_{no:04d}", "row": i % PER + 1}) + "\n")
            part.append(img)
            if len(part) == PER or i == len(cs) - 1:
                cv2.imwrite(f"{out}/sheet_{no:04d}.jpg", cv2.cvtColor(np.vstack(part), cv2.COLOR_RGB2BGR),
                            [cv2.IMWRITE_JPEG_QUALITY, 88])  # fmt: skip
                part, no = [], no + 1
    print(len(cs), "candidates on", no, "sheets")


if __name__ == "__main__":
    main(*sys.argv[1:3])
