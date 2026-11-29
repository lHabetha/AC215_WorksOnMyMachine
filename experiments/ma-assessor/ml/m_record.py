"""Approach M: no photo at all. MassGIS itself redrew some building outlines from the 2025 photo (SOURCEDATE >= 2024).

Most outlines still date from 2011/12, so an outline with a 2025 date is a free hint that the building is new or was
changed (or was only redrawn). It costs nothing and covers the whole state, but it is not a comparison of 2023 with
2025. An outline drawn from a 2016 to 2023 photo gets a low score (the building changed before our first photo).

    python m_record.py <out.jsonl>
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

from common import cand, load_views, outlines, parcel_mask, write_jsonl


def main(out: str) -> None:
    rows = []
    for v in load_views():
        px = int(v.extra.get("px") or 0)
        shape = (px, px)
        par = parcel_mask(v, shape)
        polys = [(p, y, cv2.contourArea(p.astype(np.float32)) * v.m_per_px**2) for p, y in outlines(v, shape)]
        cands = []
        for i, (p, year, m2) in enumerate(polys):
            if year < 2016:
                continue
            m = np.zeros(shape, np.uint8)
            cv2.fillPoly(m, [np.round(p).astype(np.int32)], 1)
            inside = float(par[m.astype(bool)].mean()) if m.any() else 0.0
            main = any(a >= 60 for j, (_, _, a) in enumerate(polys) if j != i)
            kind = "new_building" if m2 >= 120 or (m2 >= 60 and not main) else "outbuilding"
            base = 0.8 if year >= 2024 else 0.15
            cands.append(
                cand(kind, base * (0.2 + 0.8 * inside), p, shape, v.m_per_px, year=year, inside=round(inside, 2))
            )
        rows.append({"parcel_id": v.parcel_id, "view": v.view, "candidates": cands})
    print(write_jsonl(Path(out), rows), "views")


if __name__ == "__main__":
    main(sys.argv[1])
