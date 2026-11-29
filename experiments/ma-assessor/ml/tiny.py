"""A tiny synthetic view folder to test every script end to end without the real photos.

Views are placed on real MassGIS buildings (so `outlines()` works), the pictures are drawn: green ground, grey roofs
where the outlines are, a shadow on opposite sides in the two flights, and in some 2025 pictures a new shed and a
pool. Also writes fake labels in the `eval/LABELING.md` format.

    MA_VIEWS=<dir> python tiny.py <dir> [n]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

from common import _structures


def main(out: str, n: int = 12) -> None:
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    s = _structures()
    rng = np.random.default_rng(0)
    big = s[s.geometry.area.between(100, 250)].sample(n, random_state=1)
    rows, labels = [], []
    for i, g in enumerate(big.geometry):
        c = g.centroid
        half = 30.0
        bounds = (c.x - half, c.y - half, c.x + half, c.y + half)
        px, mpp = 400, 2 * half / 400
        hit = s.iloc[s.sindex.query(g.buffer(half * 1.5))]
        imgs = {}
        for t, (sx, sy) in (("a", (12, 8)), ("b", (-12, -8))):
            img = np.zeros((px, px, 4), np.float32)
            img[:] = (70, 110, 60, 170)
            img += rng.normal(0, 6, img.shape)
            for poly in hit.geometry:
                for p in getattr(poly, "geoms", [poly]):
                    xy = np.array(p.exterior.coords)[:, :2]
                    q = np.stack([(xy[:, 0] - bounds[0]) / mpp, (bounds[3] - xy[:, 1]) / mpp], 1).astype(np.int32)
                    cv2.fillPoly(img, [q + np.array([sx, sy])], (25, 30, 25, 30))
                    cv2.fillPoly(img, [q], (150, 150, 155, 120))
            imgs[t] = img
        changes = []
        if i % 3 == 0:  # a new shed and a pool in 2025
            cv2.rectangle(imgs["b"], (40, 40), (90, 80), (160, 120, 100, 130), -1)
            cv2.rectangle(imgs["b"], (300, 300), (360, 330), (60, 180, 210, 25), -1)
            k = 1000 / px
            changes = [
                {
                    "kind": "outbuilding",
                    "sure": True,
                    "what": "shed",
                    "where": [[40 * k, 40 * k], [90 * k, 40 * k], [90 * k, 80 * k], [40 * k, 80 * k]],
                },
                {
                    "kind": "pool",
                    "sure": True,
                    "what": "pool",
                    "where": [[300 * k, 300 * k], [360 * k, 300 * k], [360 * k, 330 * k], [300 * k, 330 * k]],
                },
            ]
        loc = f"F_TINY_{i:03d}"
        for t, img in imgs.items():
            img = np.clip(img, 0, 255).astype(np.uint8)
            cv2.imwrite(str(o / f"{loc}_0_{t}.jpg"), cv2.cvtColor(img[..., :3], cv2.COLOR_RGB2BGR))
            cv2.imwrite(str(o / f"{loc}_0_{t}n.png"), img[..., 3])
        f = 0.1
        rows.append(
            {
                "parcel_id": loc,
                "view": 0,
                "bounds": list(bounds),
                "px": px,
                "m_per_px": mpp,
                "outline": [[[f, f], [1 - f, f], [1 - f, 1 - f], [f, 1 - f], [f, f]]],
            }
        )
        labels.append(
            {
                "parcel_id": loc,
                "view": 0,
                "verdict": "change" if changes else "none",
                "changes": changes,
                "weight": 2.0,
                "split": "dev" if i % 2 else "test",
            }
        )
    (o / "views.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (o / "labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in labels))
    print(n, "tiny views in", o)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 12)
