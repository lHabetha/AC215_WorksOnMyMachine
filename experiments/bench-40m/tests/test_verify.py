import json

import numpy as np
import pytest
from pyproj import Transformer

from bench40m import verify
from earthgrep.layers import tile_paths
from earthgrep.testing import make_layer


def test_layer_totals_counts_cells_and_masked(tmp_path):
    make_layer(tmp_path, level_m=40, size=8, masked_frac=0.25, seed=3)
    tot = verify.layer_totals(tmp_path)
    metas = [json.loads(p.read_text()) for p in tmp_path.glob("*/*.json")]
    assert tot == {
        "tiles": 2,
        "cells": 128,
        "valid": sum(m["valid_cells"] for m in metas),
        "masked": 128 - sum(m["valid_cells"] for m in metas),
    }


def test_spot_check_matches_cog_and_flags_corruption(cog_and_layer):
    _, layer_dir, meta = cog_and_layer
    x, y = meta.cell_xy(np.array([2 * 4 + 1]))  # cell (row 2, col 1) centre in UTM
    lon, lat = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x[0], y[0])
    ok = verify.spot_check(layer_dir, n=5, seed=0, points=[("p", lat, lon)])
    assert len(ok) == 6
    assert all(r["match"] for r in ok)
    assert (ok[-1]["row"], ok[-1]["col"]) == (2, 1)
    npy, _ = tile_paths(layer_dir, meta.zone, meta.tile_id)
    arr = np.load(npy, mmap_mode="r+")
    arr[2, 1, 0] = 0 if arr[2, 1, 0] != 0 else 1
    arr.flush()
    bad = verify.spot_check(layer_dir, n=0, seed=0, points=[("p", lat, lon)])
    assert bad[0]["match"] is False


def test_zone_overlap_zero_inside_band_and_counts_outside(tmp_path):
    make_layer(tmp_path, level_m=40, size=8, masked_frac=0.0)
    assert verify.zone_overlap(tmp_path, sample=10, seed=0)["outside_band"] == 0
    meta_path = tmp_path / "11N" / "synthetic-1.json"
    m = json.loads(meta_path.read_text())
    m["transform"][2] = 900_160.0  # ~4.4 deg east of zone 11's central meridian, ~1.4 deg past its band edge at -114
    meta_path.write_text(json.dumps(m))
    res = verify.zone_overlap(tmp_path, sample=10, seed=0)
    assert res["outside_band"] == 64
    assert res["tiles_with_outside_cells"] == 1
    assert 110_000 < res["beyond_edge_m"]["max"] < 140_000  # ~1.4 deg of longitude at 35 N
    assert res["sample"]["n"] == 10
    assert res["sample"]["duplicated_in_correct_zone"] == 0  # no zone-12 tile in this layer
    assert res["sample"]["no_tile_in_correct_zone"] == 10


def test_write_manifest_lists_tiles_and_totals(tmp_path):
    make_layer(tmp_path, level_m=40, size=8)
    man = json.loads(verify.write_manifest(tmp_path).read_text())
    assert [t["tile_id"] for t in man["tiles"]] == ["synthetic-0", "synthetic-1"]
    assert set(man["tiles"][0]) >= {"tile_id", "zone", "epsg", "transform", "wgs84_bounds", "valid_cells"}
    assert man["totals"] == verify.layer_totals(tmp_path)


def test_outside_zone_band_edges():
    lon = np.array([-120.0, -119.9999, -114.0, -114.0001, -126.0])
    # band [-120, -114): the west edge belongs to zone 11 (as in LayerView.utm_zone), the east edge does not
    np.testing.assert_array_equal(verify.outside_zone_band("11N", lon), [False, False, True, False, True])
    np.testing.assert_array_equal(
        verify.outside_zone_band("12N", np.array([-114.0, -108.0001, -108.0])), [False, False, True]
    )


def test_out_of_band_ids_flags_shifted_tile(tmp_path):
    from earthgrep_index.layerview import LayerView, internal_ids

    make_layer(tmp_path, level_m=40, size=8, masked_frac=0.0)
    meta_path = tmp_path / "11N" / "synthetic-1.json"
    m = json.loads(meta_path.read_text())
    m["transform"][2] = 900_160.0
    meta_path.write_text(json.dumps(m))
    layer = LayerView(tmp_path)
    ids = np.concatenate([internal_ids(0, np.array([0, 1])), internal_ids(1, np.array([0]))])
    np.testing.assert_array_equal(verify.out_of_band_ids(layer, ids), [False, False, True])


def _write(layer_dir, tile_id, zone, epsg, x0, y0, data):
    from earthgrep.layers import TileMeta, write_tile

    h, w = data.shape[:2]
    valid = int((data[..., 0] != -128).sum())
    write_tile(
        layer_dir, TileMeta(tile_id, 2024, 40, epsg, zone, (40.0, 0.0, x0, 0.0, 40.0, y0), h, w, valid, "x"), data
    )


def _overlap_layer(tmp_path, b_masked: bool):
    """Tile a (zone 11N) reaches ~1.4 deg past the band edge into zone 12; tile b (zone 12N) covers the same ground.
    Every cell of both tiles holds the same vector, so a duplicate has cosine ~1."""
    from earthgrep.aef import quantise
    from earthgrep.testing import unit

    v = quantise(unit(np.random.default_rng(4).normal(size=(1, 64))))[0]
    a = np.broadcast_to(v, (8, 8, 64)).copy()
    _write(tmp_path, "a", "11N", 32611, 900_160.0, 3_920_000.0, a)
    lon, lat = Transformer.from_crs(32611, 4326, always_xy=True).transform(900_160.0, 3_920_000.0)
    x, y = Transformer.from_crs(4326, 32612, always_xy=True).transform(lon, lat)
    b = np.broadcast_to(v, (64, 64, 64)).copy()
    if b_masked:
        b[:] = -128
    _write(tmp_path, "b", "12N", 32612, x - 1000.0, y - 1000.0, b)


def test_zone_overlap_counts_duplicates_in_the_correct_zone(tmp_path):
    _overlap_layer(tmp_path, b_masked=False)
    res = verify.zone_overlap(tmp_path, sample=20, seed=0)
    assert res["outside_band"] == 64
    assert res["sample"]["duplicated_in_correct_zone"] == 20
    assert res["sample"]["no_tile_in_correct_zone"] == 0
    assert res["sample"]["cosine_min"] > 0.999


def test_zone_overlap_masked_neighbour_is_not_a_duplicate(tmp_path):
    _overlap_layer(tmp_path, b_masked=True)
    s = verify.zone_overlap(tmp_path, sample=20, seed=0)["sample"]
    assert (s["duplicated_in_correct_zone"], s["no_tile_in_correct_zone"]) == (0, 0)


def test_spot_check_point_on_masked_cell_raises_with_id(cog_and_layer):
    _, layer_dir, meta = cog_and_layer  # conftest masks row 0, cols 0..2 of the 10 m grid -> l40 cell (0, 0)
    x, y = meta.cell_xy(np.array([0]))
    lon, lat = Transformer.from_crs(meta.epsg, 4326, always_xy=True).transform(x[0], y[0])
    with pytest.raises(ValueError, match="seed-7"):
        verify.spot_check(layer_dir, n=0, seed=0, points=[("seed-7", lat, lon)])


def test_spot_check_point_outside_layer_raises_with_id(cog_and_layer):
    _, layer_dir, _ = cog_and_layer
    with pytest.raises(ValueError, match="far-seed"):
        verify.spot_check(layer_dir, n=0, seed=0, points=[("far-seed", 47.0, 8.0)])
