import geopandas as gpd
import numpy as np
import pytest
from affine import Affine
from pyproj import Transformer
from shapely.geometry import box

from earthgrep.aef import quantise
from earthgrep.concepts import Probe, latest
from earthgrep.layers import TileMeta, write_tile
from earthgrep.testing import unit
from earthgrep_index.layerview import LayerView
from earthgrep_probes.train import choose_threshold, train, validate

SIZE, LEVEL = 64, 80
TILES = {  # state -> (tile id, epsg, transform): south-up like AEF, two different zones
    "AA": ("a", 32614, (80.0, 0.0, 600_160.0, 0.0, 80.0, 3_520_000.0)),
    "BB": ("b", 32615, (80.0, 0.0, 400_160.0, 0.0, 80.0, 3_520_000.0)),
}
BLOBS = {"AA": [(5, 5), (5, 40), (30, 20), (45, 50), (55, 8)], "BB": [(10, 10), (40, 40)]}
UNREGISTERED = {"AA": [(20, 50)], "BB": [(20, 50)]}  # look-alikes the registry does not list


def _poly(tf, epsg, r0, c0, n=4):
    (xa, ya), (xb, yb) = Affine(*tf) @ (c0, r0), Affine(*tf) @ (c0 + n, r0 + n)
    lon, lat = Transformer.from_crs(epsg, 4326, always_xy=True).transform([xa, xb], [ya, yb])
    return box(min(lon), min(lat), max(lon), max(lat))


@pytest.fixture
def scene(tmp_path):
    rng = np.random.default_rng(1)
    target = unit(rng.normal(size=64))
    rows, shapes = [], {}
    for state, (tid, epsg, tf) in TILES.items():
        vecs = unit(rng.normal(size=(SIZE, SIZE, 64)))
        for r, c in BLOBS[state] + UNREGISTERED.get(state, []):
            vecs[r : r + 4, c : c + 4] = unit(target + 0.1 * rng.normal(size=(4, 4, 64)))
        meta = TileMeta(tid, 2024, LEVEL, epsg, "14N" if epsg == 32614 else "15N", tf, SIZE, SIZE, SIZE * SIZE, "syn")
        write_tile(tmp_path / "layers" / "2024" / "l80", meta, quantise(vecs))
        coarse = quantise(unit(vecs.reshape(16, 4, 16, 4, 64).mean(axis=(1, 3))))  # l320 = mean of 4x4 l80 cells
        cmeta = TileMeta(tid, 2024, 320, epsg, meta.zone, (320.0, *tf[1:4], 320.0, tf[5]), 16, 16, 256, "syn")
        write_tile(tmp_path / "layers" / "2024" / "l320", cmeta, coarse)
        shapes[state] = box(*meta.wgs84_bounds()).buffer(0.01)
        rows += [{"name": f"{state}{i}", "state": state, "year": 2019, "cap_ac_mw": 5.0, "area_ha": 10.0,
                  "geometry": _poly(tf, epsg, r, c)} for i, (r, c) in enumerate(BLOBS[state])]  # fmt: skip
    registry = gpd.GeoDataFrame(rows, crs=4326)
    return LayerView(tmp_path / "layers" / "2024" / "l80"), registry, shapes, target


def test_train_finds_the_concept_and_sets_a_threshold(scene, tmp_path):
    layer, registry, shapes, target = scene
    probe = train("solar_farm", layer, registry, shapes, ["AA"], ["BB"], [], 2024, "synthetic", per_site=50,
                  random_rate=0.05, hard_per_tile=20)  # fmt: skip
    others = unit(np.random.default_rng(5).normal(size=(200, 64))).astype(np.float32)
    assert probe.logit(unit(target)[None].astype(np.float32))[0] > probe.logit(others).max()  # concept beats random
    assert 0 < probe.threshold < 1
    assert probe.manifest["counts"]["positive_sites"] == len(BLOBS["AA"])
    assert probe.manifest["counts"]["hard_negatives"] > 0
    assert probe.metrics["validation"]["BB"]["n_true"] == 2
    assert abs(probe.threshold_logit - probe.metrics["threshold"]["logit"]) < 1e-3
    path = probe.save(tmp_path / "concepts")
    assert latest(tmp_path / "concepts", "solar_farm") == path
    assert Probe.load(path).version == probe.version


def test_train_refuses_overlapping_states(scene):
    layer, registry, shapes, _ = scene
    with pytest.raises(ValueError, match="overlap"):
        train("solar_farm", layer, registry, shapes, ["AA"], ["AA"], [], 2024, "synthetic")


def test_choose_threshold():
    objs = [(0.99, True), (0.97, True), (0.95, False), (0.9, True), (0.8, False), (0.7, False)]
    thr, prec, n = choose_threshold(objs, 0.75)
    assert (thr, n) == (0.9, 4)
    assert prec == 0.75
    thr, _, _ = choose_threshold(objs, 0.99)  # unreachable: most precise prefix
    assert thr == 0.97


def test_train_mlp_on_multiscale_features(scene, tmp_path):
    layer, registry, shapes, _ = scene
    probe = train("solar_farm", layer, registry, shapes, ["AA"], ["BB"], [], 2024, "synthetic",
                  features=["l80", "l320", "n3"], model="mlp", random_rate=0.05, hard_per_tile=20)  # fmt: skip
    assert probe.model["type"] == "mlp"
    assert probe.features == ["l80", "l320", "n3"]
    assert len(probe.model["mean"]) == 192
    path = probe.save(tmp_path / "concepts")
    again = Probe.load(path)
    x = np.random.default_rng(0).normal(size=(5, 192)).astype(np.float32)
    np.testing.assert_allclose(again.predict(x), probe.predict(x), rtol=1e-6)
    assert probe.metrics["validation"]["BB"]["n_true"] == 2


def test_legacy_probe_json_loads(tmp_path):
    import json

    p = tmp_path / "probe.json"
    p.write_text(json.dumps({"concept": "solar_farm", "weights": [0.5] * 64, "bias": -1.0, "threshold": 0.9,
                             "version": "abc", "manifest": {}, "metrics": {}, "created": "2026-10-13"}))  # fmt: skip
    probe = Probe.load(p)
    assert probe.version == "abc"
    assert probe.features == ["l80"]
    w, b = probe.linear_weights()
    assert b == -1.0
    np.testing.assert_allclose(w, 0.5)


def test_ensemble_averages_member_logits_and_validates(scene, tmp_path):
    layer, registry, shapes, _ = scene
    members = [
        train("solar_farm", layer, registry, shapes, ["AA"], ["BB"], [], 2024, "synthetic", features=["l80"],
              model="mlp", random_rate=0.05, hard_per_tile=20, seed=sd)
        for sd in (0, 1)
    ]  # fmt: skip
    ens = Probe.ensemble(members, manifest={"ensemble_of": [m.version for m in members]})
    x = np.random.default_rng(0).normal(size=(7, 64)).astype(np.float32)
    np.testing.assert_allclose(ens.logit(x), (members[0].logit(x) + members[1].logit(x)) / 2, rtol=1e-5)
    assert not ens.is_linear
    validate(ens, layer, registry, shapes, ["BB"], 2024)
    assert ens.metrics["validation"]["BB"]["n_true"] == 2
    again = Probe.load(ens.save(tmp_path / "concepts"))
    np.testing.assert_allclose(again.logit(x), ens.logit(x), rtol=1e-6)
    with pytest.raises(ValueError, match="share concept and features"):
        Probe.ensemble([members[0], Probe.logistic("solar_farm", [0.0] * 192, 0.0, 0.5, ["l80", "l320", "n3"])])
