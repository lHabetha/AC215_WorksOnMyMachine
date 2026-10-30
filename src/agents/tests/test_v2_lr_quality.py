"""E2 driver (LR quality) on a FakeSearch whose results carry cell vectors and land partly on the truth."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np
import pytest

from earthgrep.search_v2 import Cell, SampleRequest, SampleResponse, SearchV2Request, SearchV2Response
from earthgrep_agents.v2.evals import lr_quality
from earthgrep_agents.v2.evals.lr_quality import E2, VARIANTS, parser, table
from earthgrep_agents.v2.fakes import FakeSearch

TRUTH = {
    "type": "FeatureCollection",
    "features": [
        {"id": f"t{i}", "type": "Feature", "geometry": {"type": "Point", "coordinates": [-71.5 + 0.05 * i, 42.3]}}
        for i in range(20)
    ]
    + [
        {
            "id": "poly",
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[-72, 42], [-71.9, 42], [-71.9, 42.1], [-72, 42]]]},
        }
    ],
}


def _vec(seed: int) -> list[float]:
    v = np.random.default_rng(seed).normal(size=64)
    return (v / np.linalg.norm(v)).tolist()


class VecSearch(FakeSearch):
    """Results with cell vectors; the first 8 results of every scan sit on truth points."""

    async def search(self, req: SearchV2Request) -> SearchV2Response:
        r = await super().search(req)
        pts: list[tuple[float, float]] = [(-71.5 + 0.05 * i, 42.3) for i in range(20)]
        k = len(self.calls)
        for i, s in enumerate(r.sites):
            if i < 8:
                lon, lat = pts[(i + k) % len(pts)]
                s.lon, s.lat = lon, lat
            s.cells = [
                Cell(cell_id=c.cell_id, lon=s.lon, lat=s.lat, score=c.score, vector=_vec(c.cell_id % 1000))
                for c in s.cells or []
            ]
        return r

    async def sample(self, req: SampleRequest) -> SampleResponse:
        r = await super().sample(req)
        for c in r.cells[:300]:
            c.vector = _vec(c.cell_id % 997)
        return r


def args(extra: list[str] | None = None) -> argparse.Namespace:
    return parser().parse_args(["--url", "http://x", "--truth", "t.json", "--regions", "US-MA", *(extra or [])])


def test_e2_rows() -> None:
    fs = VecSearch()
    rows = asyncio.run(E2(fs, json.loads(json.dumps(TRUTH)), ["US-MA"], args()).run())
    assert [(r.variant, r.round) for r in rows[:2]] == [("initial", 0), ("initial", 0)]
    assert {r.scan_rule for r in rows[:2]} == {"lr", "base"}
    assert len(rows) == 2 + 2 * len(VARIANTS)
    assert any(r.recall > 0 for r in rows)
    assert all(0 <= r.precision <= 1 for r in rows)
    refine = [r for r in rows if r.round > 0]
    assert all(r.yes_labels + r.no_labels > 0 for r in refine)
    assert all(r.scan_rule == "lr" for r in refine)
    assert refine[0].cum_recall >= refine[0].recall
    assert "anchored-nobg" in table(rows)
    lr_scans = [c[1] for c in fs.calls if c[0] == "search"]
    assert all(c.cell_vectors and c.return_cells for c in lr_scans)


def test_flip_and_holdout() -> None:
    e2 = E2(VecSearch(), json.loads(json.dumps(TRUTH)), ["US-MA"], args(extra=["--flip", "1", "--examples", "5"]))
    assert len(e2.examples) == 5
    assert len(e2.held) == 16
    site = asyncio.run(VecSearch().search(SearchV2Request(regions=["US-MA"], vector=_vec(1), return_cells=True))).sites[
        0
    ]
    assert e2.label(site) == -1.0  # on truth, flipped
    assert e2.label(site) == -1.0  # the same flip on a second look


def test_too_few_examples() -> None:
    class NoVec(VecSearch):
        async def vector_cells(self, req: object) -> dict:
            return {"items": [], "layer": "l40-2025", "stats": {}}

    with pytest.raises(RuntimeError, match="examples have vectors"):
        asyncio.run(E2(NoVec(), json.loads(json.dumps(TRUTH)), ["US-MA"], args()).run())


def test_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import earthgrep_agents.v2.search_client as sc

    class Http(VecSearch):
        def __init__(self, *a: object, **k: object) -> None:
            super().__init__()

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(sc, "HttpSearchV2", Http)
    t = tmp_path / "truth.json"
    t.write_text(json.dumps(TRUTH))
    out = tmp_path / "e2.json"
    argv = ["--url", "http://x", "--truth", str(t), "--regions", "US-MA", "--rounds", "1", "--out", str(out)]
    assert lr_quality.main(argv) == 0
    assert len(json.loads(out.read_text())["rows"]) == 2 + len(VARIANTS)


def test_example_request_points_on_features() -> None:
    from earthgrep_agents.geometry import in_geometry
    from earthgrep_agents.v2.evals.lr_quality import _centre, example_request

    ell = {"type": "Polygon", "coordinates": [[[0, 0], [10, 0], [10, 1], [1, 1], [1, 10], [0, 10], [0, 0]]]}
    lon, lat = _centre(ell)
    assert in_geometry(lon, lat, ell)  # the vertex mean (about 3.3, 3.3) lies outside the L
    assert _centre({"type": "LineString", "coordinates": [[0, 0], [2, 0]]}) == (1.0, 0.0)
    feats = [
        {"id": "a", "geometry": ell},
        {"id": "b", "geometry": {"type": "Point", "coordinates": [5, 5]}},
        {"id": "c", "geometry": {"type": "LineString", "coordinates": [[0, 0], [2, 0]]}},
    ]
    req = example_request(feats)
    assert [p["id"] for p in req.polygons] == ["a"]
    assert [(p["id"], p["lon"], p["lat"]) for p in req.points] == [("b", 5.0, 5.0), ("c", 1.0, 0.0)]
