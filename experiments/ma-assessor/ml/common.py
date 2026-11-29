"""Shared helpers for the non-LLM change detectors: read the exported views, masks, MassGIS outlines, polygons, output.

A view folder (written by `export_views.py` without `--px`) holds `<LOC_ID>_<view>_{a,b}.jpg` (a = spring 2023,
b = spring 2025, RGB at 15 cm), `<LOC_ID>_<view>_{a,b}n.png` (near infrared) and `views.jsonl` (bounds in EPSG:6348,
`m_per_px`, parcel outline in picture fractions, x right, y down).

Every detector writes one JSON line per view:
`{"parcel_id", "view", "candidates": [{"kind", "score": 0..1, "poly": [[x, y], ...] in 0..1000, "area_m2", ...}]}`
`kind` is a kind of docs/assessor/CONTRACT.md or "other". Candidates are ranked by score; low scores stay in the list
(the evaluation picks the threshold), so a view is never empty only because nothing was sure.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np

DATA = Path(os.environ.get("MA_DATA", Path.home() / "earthgrep-work/ma-data"))
VIEWS = Path(os.environ.get("MA_VIEWS", DATA / "frame/f_nat"))
WORK = Path(os.environ.get("MA_WORK", Path.home() / "earthgrep-work/ml-work"))  # caches, weights, sheets: not in git
KINDS = (
    "new_building",
    "addition",
    "outbuilding",
    "pool",
    "deck",
    "solar",
    "paving",
    "dock",
    "demolition",
    "site_work",
    "other",
)
SQFT_PER_M2 = 10.7639


@dataclass
class View:
    parcel_id: str
    view: int
    bounds: tuple[float, float, float, float]
    m_per_px: float
    outline: list[list[list[float]]]
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.parcel_id}_{self.view}"


def load_views(folder: Path = VIEWS, ids: list[str] | None = None) -> list[View]:
    """The views that have both photos, in file order (optionally only these parcels)."""
    want = set(ids) if ids else None
    out = []
    for line in (folder / "views.jsonl").read_text().splitlines():
        r = json.loads(line)
        if "error" in r or (want and r["parcel_id"] not in want):
            continue
        out.append(View(r["parcel_id"], int(r["view"]), tuple(r["bounds"]), float(r["m_per_px"]), r["outline"], r))
    return out


def read_pair(v: View, folder: Path = VIEWS) -> tuple[np.ndarray, np.ndarray]:
    """(2023, 2025) as H x W x 4 uint8 RGBN on the same grid."""
    out = []
    for t in ("a", "b"):
        bgr = cv2.imread(str(folder / f"{v.key}_{t}.jpg"), cv2.IMREAD_COLOR)
        if bgr is None:
            raise FileNotFoundError(folder / f"{v.key}_{t}.jpg")
        rgb = bgr[..., ::-1]
        nir = cv2.imread(str(folder / f"{v.key}_{t}n.png"), cv2.IMREAD_GRAYSCALE)
        if nir is None or nir.shape != rgb.shape[:2]:
            nir = np.zeros(rgb.shape[:2], np.uint8)
        out.append(np.dstack([rgb, nir]))
    return out[0], out[1]


def parcel_mask(v: View, shape: tuple[int, int]) -> np.ndarray:
    """True inside the parcel (holes cut out). Rings come as picture fractions."""
    h, w = shape
    m = np.zeros(shape, np.uint8)
    rings = [np.round(np.array(r) * [w, h]).astype(np.int32) for r in v.outline if len(r) >= 3]
    if rings:
        cv2.fillPoly(m, rings, 1)  # even-odd fill: an inner ring is a hole
    return m.astype(bool)


@lru_cache(maxsize=1)
def _structures() -> Any:
    import geopandas as gpd

    path = os.environ.get("MA_STRUCTURES", str(DATA / "base/structures.parquet"))
    s = gpd.read_parquet(path, columns=["STRUCT_ID", "SOURCEDATE", "geometry"])
    s["year"] = (s["SOURCEDATE"].fillna(0) // 10000).astype(int)
    return s


def outlines(v: View, shape: tuple[int, int]) -> list[tuple[np.ndarray, int]]:
    """MassGIS building outlines that touch the view: (N x 2 pixel polygon, year of the photo it was drawn from)."""
    from shapely.geometry import box

    s = _structures()
    west, b, r, t = v.bounds
    hit = s.iloc[s.sindex.query(box(west, b, r, t), predicate="intersects")]
    kx, ky = shape[1] / (r - west), shape[0] / (t - b)
    out = []
    for geom, year in zip(hit.geometry, hit["year"], strict=True):
        for poly in getattr(geom, "geoms", [geom]):
            if poly.geom_type == "Polygon":
                xy = np.array(poly.exterior.coords)[:, :2]
                out.append((np.stack([(xy[:, 0] - west) * kx, (t - xy[:, 1]) * ky], 1), int(year)))
    return out


def mask_polys(m: np.ndarray, eps_px: float = 2.0, max_pts: int = 24) -> list[np.ndarray]:
    """Outer contours of a mask as simplified pixel polygons, largest first."""
    cs, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in sorted(cs, key=cv2.contourArea, reverse=True):
        e = eps_px
        p = cv2.approxPolyDP(c, e, True)
        while len(p) > max_pts:
            e *= 1.5
            p = cv2.approxPolyDP(c, e, True)
        if len(p) >= 3:
            out.append(p[:, 0, :].astype(np.float64))
    return out


def to_k(poly_px: np.ndarray, shape: tuple[int, int]) -> list[list[int]]:
    """Pixel polygon -> 0..1000 picture scale (x right, y down)."""
    h, w = shape
    return [[round(float(x) / w * 1000), round(float(y) / h * 1000)] for x, y in poly_px]


def box_poly(x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    return np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], np.float64)


def cand(
    kind: str,
    score: float,
    poly_px: np.ndarray,
    shape: tuple[int, int],
    m_per_px: float,
    area_px: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """One candidate in the output format; area from the mask when given, else from the polygon."""
    a = float(area_px) if area_px is not None else float(cv2.contourArea(poly_px.astype(np.float32)))
    return {
        "kind": kind if kind in KINDS else "other",
        "score": round(float(np.clip(score, 0, 1)), 4),
        "poly": to_k(poly_px, shape),
        "area_m2": round(a * m_per_px**2, 1),
        **extra,
    }


def write_jsonl(path: Path, rows: Iterator[dict[str, Any]] | list[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w") as f:
        for r in rows:
            r["candidates"] = sorted(r["candidates"], key=lambda c: -c["score"])
            f.write(json.dumps(r) + "\n")
            n += 1
    return n


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def device() -> Any:
    import torch

    best = "mps" if torch.backends.mps.is_available() else "cpu"
    return torch.device(os.environ.get("MA_DEVICE", best))
