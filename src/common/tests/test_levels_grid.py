import pytest

from earthgrep.config import Settings
from earthgrep.grid import Cell, cell_at, pack, unpack
from earthgrep.levels import SearchTiers, factor, layer_name, overview_index


@pytest.mark.parametrize("m,f,k", [(10, 1, 0), (20, 2, 1), (40, 4, 2), (80, 8, 3), (320, 32, 5)])
def test_levels(m, f, k):
    assert factor(m) == f
    assert overview_index(m) == k
    assert layer_name(m) == f"l{m}"


@pytest.mark.parametrize("bad", [0, 5, 30, 100, 300])
def test_levels_reject_non_overview_sizes(bad):
    with pytest.raises(ValueError):
        factor(bad)


def test_tiers_must_go_coarse_to_fine():
    assert SearchTiers(ann_m=40, fine_m=10, coarse_m=None).levels == [40, 10]
    with pytest.raises(ValueError):
        SearchTiers(ann_m=20, fine_m=80)


def test_settings_from_env():
    s = Settings.from_env({"EARTHGREP_ANN_M": "40", "EARTHGREP_FINE_M": "10", "EARTHGREP_COARSE_M": "off"})
    assert s.tiers.levels == [40, 10]
    assert s.layer_dir(2024, 40).as_posix() == "data/layers/2024/l40"


def test_pack_roundtrip_and_positive():
    c = Cell(zone=10, south=False, level_m=80, row=4_100_000 // 80, col=700_000 // 80)
    cid = pack(c)
    assert 0 < cid < 2**63
    assert unpack(cid) == c
    s = Cell(zone=60, south=True, level_m=10, row=999_999, col=99_999)
    assert unpack(pack(s)) == s


def test_cells_nest_across_levels():
    x, y = 712_345.0, 3_912_345.0
    fine = cell_at(32611, 20, x, y)
    for level in (40, 80, 160, 320):
        fine = fine.parent()
        assert fine == cell_at(32611, level, x, y)
    assert cell_at(32611, 40, x, y) in cell_at(32611, 80, x, y).children()
