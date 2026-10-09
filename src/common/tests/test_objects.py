import numpy as np

from earthgrep.objects import components, iter_objects


def _two_blobs():
    g = np.zeros((60, 60), np.float32)
    g[5:10, 5:10] = 0.9
    g[40:50, 40:44] = 0.8
    return g


def test_components_ranks_by_max():
    comps = components(_two_blobs(), thresh=0.5)
    assert [c["cells"] for c in comps] == [25, 40]
    assert comps[0]["max"] > comps[1]["max"]


def test_iter_objects_finds_both_and_stops():
    g = _two_blobs()
    g[g == 0] = -np.inf
    objs = list(iter_objects(g, n=10, cell_m=80))
    assert [len(o["rows"]) for o in objs] == [25, 40]
    assert objs[0]["area_ha"] == 25 * 0.64
