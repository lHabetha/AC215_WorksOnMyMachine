"""Draw the traced outlines back onto the 2025 (and 2023) close-ups, to check them by eye: overlay.py <checks> <out.jpg>"""

import json
import sys

import cv2
import numpy as np

import photos
from calibrate import ground

PX = 300


def main(src: str, out: str) -> None:
    cells = []
    for r in map(json.loads, open(src)):
        a, b, _ = photos.pair_rgb(photos.snap(tuple(r["bounds"])), PX)
        l, bt, rr, t = r["bounds"]
        g = ground(r["answer"], r["bounds"])
        xy = np.array(g.exterior.coords) if g is not None else np.zeros((0, 2))
        p = np.stack([(xy[:, 0] - l) / (rr - l) * PX, (t - xy[:, 1]) / (t - bt) * PX], 1) if len(xy) else xy
        imgs = [a.copy(), b.copy()]
        k = 0 if r["answer"]["kind"] == "demolition" else 1
        if len(p):
            cv2.polylines(imgs[k], [np.round(p * 8).astype(np.int32)], True, (52, 245, 109), 1, cv2.LINE_AA, shift=3)
        c = np.hstack(imgs)
        txt = f"{r['answer']['kind']} {r['answer']['certainty']}  {g.area * 10.764 if g is not None else 0:.0f} sq ft"
        bar = np.zeros((18, c.shape[1], 3), np.uint8)
        cv2.putText(bar, txt, (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
        cells.append(np.vstack([bar, c]))
    while len(cells) % 3:
        cells.append(np.zeros_like(cells[0]))
    img = np.vstack([np.hstack(cells[i : i + 3]) for i in range(0, len(cells), 3)])
    cv2.imwrite(out, cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 86])


if __name__ == "__main__":
    main(*sys.argv[1:3])
