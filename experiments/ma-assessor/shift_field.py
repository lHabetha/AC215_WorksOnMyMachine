"""One smooth offset map between the 2023 and the 2025 flight, for all tiles.

Measured on 29 Nov 2026 over Barnstable: phase correlation on a single property is fooled by shadows (the sun stood on
opposite sides in the two flights): 46 % of 100 m windows give an impossible offset, and the others scatter by 1 m. In
400 m windows the strongest matches agree: the true offset is 0.1 to 0.6 m. So the offset comes from 400 m windows
every 500 m, only credible ones count, and each point takes the median of the windows within 1.5 km.

    python shift_field.py   ->  /nvme/base/shift_field.npz (x, y, dx, dy in metres; moves 2023 onto 2025, y up)
"""

import glob
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import cv2
import numpy as np
import rasterio
from scipy.spatial import cKDTree

import photos

WIN, STEP, RADIUS, MIN_STRENGTH = 400, 500, 1500.0, 0.03


def cells(corner: tuple[int, int]) -> list[tuple[float, ...]]:
    cv2.setNumThreads(1)
    x0, y0 = corner
    out = []
    for i in range(3):
        for j in range(3):
            x, y = x0 + i * STEP + 50, y0 + j * STEP + 50
            w = (x, y, x + WIN, y + WIN)
            o, n = photos.read(2023, w), photos.read(2025, w)
            if (o[..., 0] == 0).mean() > 0.1 or (n[..., 0] == 0).mean() > 0.1:
                continue
            a, b = photos._grad(o), photos._grad(n)
            han = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
            (dx, dy), s = cv2.phaseCorrelate(a, b, han)
            out.append((x + WIN / 2, y + WIN / 2, dx * photos.RES, -dy * photos.RES, s))
    return out


def main() -> None:
    corners = []
    for f in glob.glob(f"{photos.PAIR}/*_2023.tif"):
        if os.path.exists(f.replace("_2023", "_2025")):
            with rasterio.open(f) as d:
                corners.append((int(d.bounds.left), int(d.bounds.bottom)))
    with ProcessPoolExecutor(40) as ex:
        r = np.array([c for cs in ex.map(cells, corners) for c in cs])
    d = np.hypot(r[:, 2], r[:, 3])
    ok = r[(d < 1.0) & (r[:, 4] > MIN_STRENGTH)]
    print(f"{len(r)} windows, {len(ok)} credible", flush=True)
    tree = cKDTree(ok[:, :2])
    med = np.median(ok[:, 2:4], 0)
    out = []
    for x, y in r[:, :2]:
        near = tree.query_ball_point((x, y), RADIUS)
        out.append(np.median(ok[near, 2:4], 0) if len(near) >= 4 else med)
    out = np.array(out)
    np.savez("/nvme/base/shift_field.npz", x=r[:, 0], y=r[:, 1], dx=out[:, 0], dy=out[:, 1])
    s = np.hypot(out[:, 0], out[:, 1])
    res = np.hypot(*(ok[:, 2:4] - out[cKDTree(r[:, :2]).query(ok[:, :2])[1]]).T)
    print("median", np.round(med, 3), "| field size m: median %.2f max %.2f" % (np.median(s), s.max()),
          "| windows vs field: median %.2f p90 %.2f m" % (np.median(res), np.percentile(res, 90)))  # fmt: skip


if __name__ == "__main__":
    sys.exit(main())
