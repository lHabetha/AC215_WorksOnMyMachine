import numpy as np
from shapely.geometry import box

from bench40m import showdown_eval as ev


def test_cells_within_link_distance_form_one_object_per_zone_ranked_by_peak():
    zone = np.array(["10N", "10N", "10N", "11N", "10N"])
    x = np.array([0.0, 400.0, 5000.0, 400.0, 800.0])  # 0-400-800 chain (<= 500 m steps); 5000 alone
    y = np.zeros(5)
    scores = np.array([0.5, 0.6, 0.9, 0.7, 0.4])
    objs = ev.objects(zone, x, y, scores, link_m=500)
    assert [sorted(o["cells"].tolist()) for o in objs] == [[2], [3], [0, 1, 4]]  # 3 is alone: other zone
    assert [o["peak"] for o in objs] == [2, 3, 1]


def test_hits_use_buffered_polygons_and_metrics_count_objects_and_features():
    ref = [box(0, 0, 1000, 1000), box(10_000, 0, 11_000, 1000), box(50_000, 0, 51_000, 1000)]
    px = np.array([500.0, 1050.0, 10_500.0, 30_000.0])  # 1050 m: 50 m outside feature 0, inside a 100 m buffer
    py = np.array([500.0, 500.0, 500.0, 500.0])
    objs = [
        {"cells": np.array([0]), "peak": 0},
        {"cells": np.array([1]), "peak": 1},
        {"cells": np.array([2]), "peak": 2},
        {"cells": np.array([3]), "peak": 3},
    ]
    hits = ev.hits(objs, px, py, ref, buffer_m=100)
    assert hits == [{0}, {0}, {1}, set()]
    m = ev.metrics(hits, n_ref=len(ref), top_precision=4, top_recall=3)
    assert m["precision"] == 0.75
    assert m["osm_recall"] == 2 / 3
    assert m["features_found"] == 2
