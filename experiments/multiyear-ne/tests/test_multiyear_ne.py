import json

import numpy as np
import pytest
import shapely

from earthgrep.grid import Cell, pack, unpack
from multiyear_ne import layers
from multiyear_ne.first import auc, build_year
from multiyear_ne.score import region_scores
from multiyear_ne.truth import zone_cells


def write_shard(d, region, clusters):
    """clusters: list of (int8 vectors [n, 64], uint64 ids [n]) in cluster order, in the build's format."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps({"regions": {region: {"cells": sum(len(i) for _, i in clusters)}}}))
    off, rows, buf = 0, [], bytearray()
    for v, ids in clusters:
        rows.append((off, len(ids)))
        buf += v.astype(np.int8).tobytes() + ids.astype("<u8").tobytes()
        off += len(ids) * 72
    (d / f"{region}.bin").write_bytes(bytes(buf))
    np.array(rows, dtype="<u8").tofile(d / f"{region}.offsets")


@pytest.fixture
def two_years(tmp_path, monkeypatch):
    rng = np.random.default_rng(0)
    ids = np.array([50, 10, 40, 20, 30], dtype=np.uint64)
    vecs = rng.integers(-127, 128, size=(5, 64)).astype(np.int8)
    # 2017: clusters {0: rows 0-1, 1: empty, 2: rows 2-4}; 2018: another order, same cells
    write_shard(tmp_path / "l40-2017" / "b1", "US-RI", [(vecs[:2], ids[:2]), (vecs[:0], ids[:0]), (vecs[2:], ids[2:])])
    p = [4, 0, 3, 1, 2]
    write_shard(tmp_path / "l40-2018" / "b2", "US-RI", [(vecs[p][:3], ids[p][:3]), (vecs[p][3:], ids[p][3:])])
    monkeypatch.setattr(layers, "INDEX", tmp_path)
    return ids, vecs


def test_shard_sorted_and_gather_agree_across_years(two_years):
    ids, vecs = two_years
    a_ids, a_vecs = layers.Shard(2017, "US-RI").sorted()
    b_ids, b_vecs = layers.Shard(2018, "US-RI").sorted()
    order = np.argsort(ids)
    assert np.array_equal(a_ids, ids[order])
    assert np.array_equal(a_ids, b_ids)
    assert np.array_equal(a_vecs, vecs[order])
    assert np.array_equal(b_vecs, vecs[order])
    g_ids, g_vecs = layers.Shard(2018, "US-RI").gather(np.array([30, 10, 99], dtype=np.uint64))
    assert g_ids.tolist() == [10, 30]
    assert np.array_equal(g_vecs, vecs[[1, 4]])


def test_region_scores_match_dense(two_years):
    from earthgrep.aef import decode

    ids, vecs = two_years
    q = np.ones(64, dtype=np.float32) / 8
    s_ids, s = region_scores(layers.Shard(2018, "US-RI"), q)
    order = np.argsort(ids)
    assert np.array_equal(s_ids, ids[order])
    assert np.allclose(s, decode(vecs[order]) @ q, atol=1e-6)


def test_zone_cells_centres_inside():
    # an 80 m x 80 m square aligned with the 40 m grid: exactly 4 cells
    x0, y0 = 160 + 40 * 7000, 40 * 115000
    sq = shapely.box(x0, y0, x0 + 80, y0 + 80)
    got = {unpack(int(i)) for i in zone_cells(sq, 19)}
    assert got == {Cell(19, False, 40, 115000 + r, 7000 + c) for r in (0, 1) for c in (0, 1)}
    # a sliver with no cell centre inside falls back to the cell under its representative point
    sliver = shapely.box(x0 + 1, y0 + 1, x0 + 3, y0 + 3)
    assert zone_cells(sliver, 19).tolist() == [pack(Cell(19, False, 40, 115000, 7000))]


def test_auc_and_build_year():
    assert auc(np.array([3.0, 4.0]), np.array([1.0, 2.0])) == 1.0
    assert auc(np.array([1.0]), np.array([1.0])) == 0.5
    line = np.full(9, 0.5)
    assert build_year(np.array([0.1, 0.2, 0.6, 0.4, 0.7, 0.8, 0.9, 0.9, 0.9]), line) == 2021
    assert build_year(np.full(9, 0.9), line) == 2017
    assert build_year(np.array([0.9] * 8 + [0.1]), line) is None


def test_drift_identical_and_opposite():
    from multiyear_ne.drift import summarise

    rng = np.random.default_rng(1)
    a = rng.integers(-127, 128, size=(10, 64)).astype(np.int8)
    s = summarise(a, a.copy())
    assert s["identical"] == 10
    assert s["pct"]["1"] > 0.9999
    neg = summarise(a, (-a.astype(np.int16)).astype(np.int8))
    assert neg["mean"] < -0.9999
    assert sum(neg["hist"]) == 10


def test_keyframe_ranked_and_recalls(monkeypatch):
    from multiyear_ne import keyframe

    monkeypatch.setattr(keyframe, "KS", (2, 4))
    x = np.array([0.1, 0.9, 0.5, 0.7, 0.3, 0.8])
    r = keyframe.ranked(x, 4)
    assert r.tolist() == [1, 5, 3, 2]
    assert keyframe.recalls(r, np.array([1, 3, 5, 0])) == {"2": 0.5, "4": 0.75}
