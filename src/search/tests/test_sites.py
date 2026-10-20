import numpy as np
from pyproj import Transformer

from earthgrep.grid import Cell, pack, unpack
from earthgrep_search.sites import cell_centres, make_sites, unpack_ids

ROW0, COL0 = 4_505_600 // 40, 6_400  # UTM 19N, Rhode Island


def ids_at(cells):
    return np.array([pack(Cell(19, False, 40, ROW0 + r, COL0 + c)) for r, c in cells], dtype=np.uint64)


def test_unpack_ids_matches_grid():
    cells = [Cell(19, False, 40, 112_640, 6_400), Cell(10, False, 10, 3, 4), Cell(55, True, 640, 9_000, 1_500)]
    u = unpack_ids(np.array([pack(c) for c in cells], dtype=np.uint64))
    for i, c in enumerate(cells):
        assert unpack(pack(c)) == c
        assert (u["zone"][i], bool(u["south"][i]), u["level_m"][i], u["row"][i], u["col"][i]) == (
            c.zone,
            c.south,
            c.level_m,
            c.row,
            c.col,
        )


def test_cell_centres():
    c = Cell(19, False, 40, ROW0, COL0)
    lon, lat, level = cell_centres(np.array([pack(c)], dtype=np.uint64))
    x, y = c.centre_xy()
    elon, elat = Transformer.from_crs(32619, 4326, always_xy=True).transform(x, y)
    assert abs(lon[0] - elon) < 1e-9
    assert abs(lat[0] - elat) < 1e-9
    assert level[0] == 40


def test_merge_neighbours_into_sites():
    # site A: 3 cells in a row with a 2-cell gap (bridged at 120 m); site B: far away; C: 4 cells away from A (160 m)
    cells = [(0, 0), (0, 1), (0, 4), (50, 50), (0, 8)]
    scores = np.array([0.95, 0.9, 0.7, 0.99, 0.8], np.float32)
    sites = make_sites(scores, ids_at(cells), ["US-RI"] * 5, k_sites=10, merge_m=120)
    assert [s["cell_count"] for s in sites] == [1, 3, 1]
    assert [s["similarity"] for s in sites] == [0.99, 0.95, 0.8]
    a = sites[1]
    assert a["site_id"] == f"l40-2024:{ids_at([(0, 0)])[0]}"
    assert a["area_m2"] == 3 * 1600
    w, s, e, n = a["bbox"]
    assert w < a["lon"] < e
    assert s < a["lat"] < n
    assert (e - w) * 111_320 * np.cos(np.radians(a["lat"])) >= 5 * 40 - 1  # cells 0..4, each with its half-cell margin


def test_no_merge_and_k_limit():
    cells = [(0, 0), (0, 1), (0, 2)]
    sites = make_sites(np.array([0.3, 0.2, 0.1], np.float32), ids_at(cells), ["X"] * 3, k_sites=2, merge_m=0)
    assert len(sites) == 2
    assert [s["cell_count"] for s in sites] == [1, 1]


def test_exclude_drops_whole_site():
    cells = [(0, 0), (0, 1), (0, 2), (100, 100)]
    ids = ids_at(cells)
    lon, lat, _ = cell_centres(ids)
    scores = np.array([0.9, 0.8, 0.7, 0.5], np.float32)
    # a seed 100 m from the weakest cell of the first site removes all three cells
    seed = (float(lon[2]) + 100 / (111_320 * np.cos(np.radians(lat[2]))), float(lat[2]))
    sites = make_sites(scores, ids, ["X"] * 4, k_sites=10, merge_m=120, exclude=[seed])
    assert [s["similarity"] for s in sites] == [0.5]
    far = (float(lon[0]) + 0.05, float(lat[0]))
    assert len(make_sites(scores, ids, ["X"] * 4, k_sites=10, merge_m=120, exclude=[far])) == 2


def test_empty():
    assert make_sites(np.empty(0, np.float32), np.empty(0, np.uint64), [], k_sites=5, merge_m=120) == []
