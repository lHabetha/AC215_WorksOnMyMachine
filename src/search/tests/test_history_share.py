"""The change-store storage test (earthgrep_search.history.share) on synthetic multi-year layers in the index format."""

import json

import numpy as np
import pytest

from earthgrep.aef import DIM, decode, quantise
from earthgrep_search.history import share
from earthgrep_search.history.__main__ import main
from earthgrep_search.remote import LocalStore

YEARS = (2023, 2024, 2025)


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def write_layer(root, year: int, regions: dict[str, tuple[np.ndarray, np.ndarray]], k: int = 8, seed: int = 0) -> None:
    """index/l40-<year>/b-<year>/ with one shard per region; cells sorted by a random cluster label per year, so the
    row order differs between years as in the real index."""
    build = root / "index" / f"l40-{year}" / f"b-{year}"
    build.mkdir(parents=True)
    rng = np.random.default_rng(seed + year)
    meta = {}
    for name, (ids, vecs) in regions.items():
        lab = rng.integers(k, size=len(ids))
        order = np.argsort(lab, kind="stable")
        ids, vecs, lab = ids[order], vecs[order], lab[order]
        counts = np.bincount(lab, minlength=k)
        offsets = np.zeros((k, 2), np.uint64)
        pos, start = 0, 0
        with open(build / f"{name}.bin", "wb") as f:
            for c in range(k):
                offsets[c] = (pos, counts[c])
                f.write(vecs[start : start + counts[c]].tobytes())
                f.write(ids[start : start + counts[c]].astype("<u8").tobytes())
                pos += int(counts[c]) * (DIM + 8)
                start += counts[c]
        (build / f"{name}.offsets").write_bytes(offsets.astype("<u8").tobytes())
        meta[name] = {"cells": len(ids)}
    (build / "manifest.json").write_text(json.dumps({"build_id": f"b-{year}", "k": k, "regions": meta}))


@pytest.fixture
def layers(tmp_path):
    """Regions AA-1 (40 % of cells changed in 2023), AA-2 (10 % in 2024), BB (none), AA-NONE (all, not served)."""
    rng = np.random.default_rng(1)
    plan = {"AA-1": (3000, {2023: 0.4}), "AA-2": (2000, {2024: 0.1}), "BB": (1000, {}), "AA-NONE": (500, {2023: 1.0})}
    per_year: dict[int, dict] = {y: {} for y in YEARS}
    truth = {}
    for ri, (name, (n, changed)) in enumerate(plan.items()):
        ids = (np.arange(n, dtype=np.uint64) * 7 + ri * 1_000_000).astype(np.uint64)
        base = unit(rng.normal(size=(n, DIM)))
        newest = quantise(base)
        mincos = np.ones(n)
        for y in YEARS[:-1]:
            v = unit(base + 0.01 * rng.normal(size=(n, DIM)))  # cos ~ 0.995: no change
            sel = rng.random(n) < changed.get(y, 0.0)
            v[sel] = unit(rng.normal(size=(int(sel.sum()), DIM)))  # a new vector: cos ~ 0
            q = quantise(v)
            mincos = np.minimum(mincos, np.einsum("ij,ij->i", decode(q), decode(newest)))
            per_year[y][name] = (ids, q)
        per_year[YEARS[-1]][name] = (ids, newest)
        truth[name] = mincos
    for y, regions in per_year.items():
        write_layer(tmp_path, y, regions)
    return tmp_path, truth


def test_bins_and_below():
    cos = np.array([-0.3, 0.49999, 0.5, 0.8999, 0.9, 0.95, 0.999, 1.0, 1.0001])
    h = np.bincount(share.bins(cos), minlength=share.NBINS)
    assert h.sum() == len(cos)
    assert share.below(h, 0.90) == 4  # -0.3, 0.49999, 0.5, 0.8999
    assert share.below(h, 0.95) == 5
    assert share.below(h, 0.80) == 3


def test_pick_covers_every_country_and_skips_none():
    cells = {"US-A": 100, "US-B": 100, "US-C": 100, "US-D": 10_000, "NL": 50, "US-NONE": 999, "NONE": 5, "XX-E": 0}
    got = share.pick(cells, frac=0.2, seed=0, max_cells=1000)
    assert "NL" in got
    assert not {"US-NONE", "NONE", "US-D", "XX-E"} & set(got)
    us = [r for r in got if r.startswith("US-")]
    assert sorted(us) == ["US-A", "US-B", "US-C"]  # US-D is too big; the rest never reach 0.2 of all US cells
    assert len(share.pick({"NL-1": 10, "NL-2": 10, "NL-3": 10, "NL-4": 10}, frac=0.5, seed=3, max_cells=99)) == 2
    assert share.pick(cells, frac=0.2, seed=0, max_cells=1000) == got  # seeded
    assert share.pick({"BR-AM": 5000, "BR-RR": 4000}, frac=0.1, seed=0, max_cells=10) == ["BR-RR"]  # smallest


def test_region_share_matches_direct_computation(layers):
    root, truth = layers
    keys, cells = share.layer_keys(LocalStore(root), YEARS, 40)
    assert cells["AA-1"] == 3000
    for name in ("AA-1", "AA-2", "BB"):
        res = share.region_share(str(root), keys, name, threads=4)
        assert res["cells"] == len(truth[name])
        assert res["missing_some_year"] == 0
        for tau in share.TAUS:
            # the same float32 einsum, so equal up to cells sitting on a bin edge
            assert abs(int(share.below(np.asarray(res["hist_min"]), tau)) - int((truth[name] < tau).sum())) <= 1
    assert share.below(np.asarray(share.region_share(str(root), keys, "BB", 2)["hist_min"]), 0.97) == 0


def test_cli_end_to_end_and_resume(layers):
    root, truth = layers
    out = root / "out"
    argv = ["share", str(root), "--out", str(out), "--frac", "1", "--years", *map(str, YEARS), "--workers", "2"]
    main(argv)
    summary = json.loads((out / "summary.json").read_text())
    assert summary["sampled_regions"] == 3
    assert summary["world_cells"] == 6000
    t90 = next(t for t in summary["taus"] if t["tau"] == 0.90)
    expect = sum(int((truth[r] < 0.90).sum()) for r in ("AA-1", "AA-2", "BB"))
    assert abs(t90["cells"] - expect) <= 3
    assert t90["store_tb"] == pytest.approx(share.store_bytes(t90["cells"]) / 1e12)
    assert "| 0.90 |" in (out / "summary.md").read_text()
    # a rerun reads nothing again: the region files are reused
    stamp = {p.name: p.stat().st_mtime_ns for p in (out / "regions").iterdir()}
    main(argv)
    assert {p.name: p.stat().st_mtime_ns for p in (out / "regions").iterdir()} == stamp


def test_estimate_scales_each_country_by_its_own_ratio():
    def res(region: str, n: int, kept: int) -> dict:
        h = np.zeros(share.NBINS, np.int64)
        h[0], h[-1] = kept, n - kept  # kept cells at cos < 0.5, the rest at 1.0
        return {"region": region, "cells": n, "hist_min": h.tolist(), "hist_year": {"2024": h.tolist()}}

    cells = {"AA-1": 100, "AA-2": 300, "BB": 1000, "CC": 600}  # CC unsampled: pooled ratio
    out = share.estimate(cells, [res("AA-1", 100, 50), res("BB", 1000, 100)], (0.90,), boot=50)
    t = out["taus"][0]
    pooled = 150 / 1100
    assert t["cells"] == pytest.approx(400 * 0.5 + 1000 * 0.1 + 600 * pooled)
    assert out["countries_sampled"] == 2
    assert out["countries"] == 3
    assert t["share_90"][0] <= t["share"] <= t["share_90"][1]
