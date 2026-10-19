import argparse

import pytest

from bench40m import layersel
from earthgrep.testing import make_layer
from earthgrep_index.layerview import LayerView, internal_ids


def _layer(tmp_path):
    make_layer(tmp_path / "l20", level_m=20, size=16, seed=5)
    return tmp_path / "l20"


def test_whole_layer_by_default(tmp_path):
    d = _layer(tmp_path)
    assert layersel.open_layer(d).tile_ids == LayerView(d).tile_ids


def test_limit_keeps_the_first_tiles_in_layer_order(tmp_path):
    d = _layer(tmp_path)
    assert layersel.open_layer(d, limit=1).tile_ids == LayerView(d).tile_ids[:1]


def test_named_tiles_in_layer_order_whatever_order_they_are_given(tmp_path):
    d = _layer(tmp_path)
    ids = LayerView(d).tile_ids
    assert layersel.open_layer(d, tiles=ids[::-1]).tile_ids == ids


def test_unknown_tile_raises_with_its_id(tmp_path):
    with pytest.raises(ValueError, match="nope"):
        layersel.open_layer(_layer(tmp_path), tiles=["nope"])


def test_limit_and_tiles_together_are_refused(tmp_path):
    with pytest.raises(ValueError, match="either"):
        layersel.open_layer(_layer(tmp_path), limit=1, tiles=["synthetic-0"])


def test_seed_tiles_ranks_tiles_by_seeds_inside(tmp_path):
    d = _layer(tmp_path)
    layer = LayerView(d)
    lat, lon = layer.latlon(internal_ids(1, layer.valid_offsets(1)[:1]))
    seeds = {"seeds": [{"seed_id": "a", "lat": float(lat[0]), "lon": float(lon[0])}]}
    assert layersel.seed_tiles(layer, seeds, 1) == [layer.tile_ids[1]]


def test_cli_options_are_shared():
    p = argparse.ArgumentParser()
    layersel.add_args(p)
    a = p.parse_args(["--tiles", "x", "y"])
    assert a.tiles == ["x", "y"]
    assert a.limit is None


def test_subset_tag_names_limit_and_tile_sets_independent_of_order():
    assert layersel.subset_tag(None, None) is None
    assert layersel.subset_tag(3, None) == "limit3"
    a = layersel.subset_tag(None, ["b", "a"])
    assert a == layersel.subset_tag(None, ["a", "b"])
    assert a.startswith("tiles-")
    assert a != layersel.subset_tag(None, ["a", "c"])
