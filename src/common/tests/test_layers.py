import numpy as np
import pytest

from earthgrep.aef import MASKED
from earthgrep.grid import cell_at, pack, tile_cell_ids, unpack
from earthgrep.layers import list_tiles, masked_rows, open_vectors
from earthgrep.testing import make_layer


def test_tile_cell_ids_match_cell_at_on_centres():
    level, west, north, h, w = 80, 600_160.0, 3_920_000.0, 5, 7
    ids = tile_cell_ids(32610, level, west, north, h, w)
    for r, c in [(0, 0), (4, 6), (2, 3)]:
        x, y = west + (c + 0.5) * level, north - (r + 0.5) * level
        assert ids[r * w + c] == pack(cell_at(32610, level, x, y))


def test_tile_cell_ids_nest_across_levels():
    fine = tile_cell_ids(32610, 40, 600_160.0, 3_920_000.0, 4, 4).reshape(4, 4)
    coarse = tile_cell_ids(32610, 80, 600_160.0, 3_920_000.0, 2, 2).reshape(2, 2)
    assert unpack(int(fine[3, 1])).parent() == unpack(int(coarse[1, 0]))


def test_tile_cell_ids_reject_misaligned_origin():
    with pytest.raises(ValueError, match="not aligned"):
        tile_cell_ids(32610, 320, 600_000.0, 3_920_000.0, 2, 2)


def test_layer_roundtrip(tmp_path):
    make_layer(tmp_path, size=16, masked_frac=0.25)
    tiles = list_tiles(tmp_path)
    assert [t.zone for t in tiles] == ["10N", "11N"]
    v = open_vectors(tmp_path, tiles[0])
    assert v.shape == (256, 64)
    assert v.dtype == np.int8
    assert (~masked_rows(v)).sum() == tiles[0].valid_cells
    assert (v[masked_rows(v)] == MASKED).all()
    assert len(set(tiles[0].cell_ids()) & set(tiles[1].cell_ids())) == 0
