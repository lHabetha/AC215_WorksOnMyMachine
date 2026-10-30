"""Offline example sources for find_examples (EARTHGREP_FAKES=1, `make up`, the CP2 laptop run, tool tests).

Deterministic made-up places, NOT real ones: names say "Fake", coordinates are random inside the asked region or
bbox (default: a rough box around Middlesex County, MA, as set_polygon's FAKE_AREAS), OSM places have square
~600 m outlines. The scripted CP2 run ("golf courses in Middlesex County, MA") gets a full example set from here.
"""

import hashlib
from typing import Any

import numpy as np

from earthgrep_agents.v2.tools.find_examples import Candidate, Found

MIDDLESEX_MA = (-71.90, 42.16, -71.02, 42.74)  # rough box [verify], same as set_polygon.FAKE_AREAS
FAKE_TOTAL = 42  # how many the fake source "knows" in a region


def _seed(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256(repr(parts).encode()).digest()[:4], "big")


def _bbox(region: str | None, bbox: list[float] | None) -> tuple[float, float, float, float]:
    if bbox:
        w, s, e, n = bbox
        return w, s, e, n
    if region:
        from earthgrep_tools import states

        try:
            return states.get_region(region).bbox
        except KeyError:
            regs = states.country_regions(region.split(",")[0])  # a country, or the first of several
            if regs:
                b = [r.bbox for r in regs]
                return min(x[0] for x in b), min(x[1] for x in b), max(x[2] for x in b), max(x[3] for x in b)
    return MIDDLESEX_MA


def _square(lon: float, lat: float, half_deg: float = 0.0035) -> dict[str, Any]:
    d = half_deg
    ring = [[lon - d, lat - d], [lon + d, lat - d], [lon + d, lat + d], [lon - d, lat + d], [lon - d, lat - d]]
    return {"type": "Polygon", "coordinates": [ring]}


NNSS = (-116.6, 36.6, -115.6, 37.4)  # rough box of the Nevada National Security Site, where NAIP has no images [verify]


class FakeExampleSources:
    """find_examples.ExampleSources without the network."""

    async def best_gsd(self, lon: float, lat: float) -> float:
        w, s, e, n = NNSS
        return 10.0 if w <= lon <= e and s <= lat <= n else 0.6

    async def osm(self, tags: list[str], region: str | None, bbox: list[float] | None, limit: int) -> Found:
        w, s, e, n = _bbox(region, bbox)
        rng = np.random.default_rng(_seed(tuple(tags), region, tuple(bbox or ())))
        out = []
        for i in range(min(limit, FAKE_TOTAL)):
            lon, lat = float(rng.uniform(w, e)), float(rng.uniform(s, n))
            point = i % 5 == 4  # some OSM places are nodes without an outline
            out.append(
                Candidate(
                    name=f"Fake {tags[0].split('=')[-1].replace('_', ' ')} {i + 1}",
                    ref=f"{'node' if point else 'way'}/{900_000_000 + _seed(lon, lat) % 10**8}",
                    lon=lon,
                    lat=lat,
                    geometry=None if point else _square(lon, lat),
                    area_m2=None if point else 600.0 * 780.0,
                    region=region,
                )
            )
        return Found(out, FAKE_TOTAL, "offline fake OSM places")

    async def wikidata(self, class_qid: str, region: str, limit: int) -> Found:
        w, s, e, n = _bbox(region, None)
        rng = np.random.default_rng(_seed(class_qid, region))
        out = [
            Candidate(f"Fake {class_qid} item {i + 1}", f"Q{90_000_000 + i}", float(rng.uniform(w, e)),
                      float(rng.uniform(s, n)))
            for i in range(min(limit, 12))
        ]  # fmt: skip
        return Found(out, 12, "offline fake Wikidata items")

    async def geocode(
        self, name: str, near: str | None, region: str | None, bbox: list[float] | None
    ) -> Candidate | None:
        if "nowhere" in name.lower():
            return None
        w, s, e, n = MIDDLESEX_MA
        h = _seed(name, near)
        return Candidate(name, None, w + (e - w) * (h % 1000) / 1000, s + (n - s) * (h // 1000 % 1000) / 1000)
