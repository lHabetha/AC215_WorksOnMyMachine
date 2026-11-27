"""Unit tests of the pipeline steps on synthetic AEF-like vectors (no network, no AWS):

uv run pytest infra/aws/pipeline
"""

from __future__ import annotations

import json
import sys
import tarfile
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "steps"))

import evaluate
import fetch
import train
import validate

import aefio


def fake_cells(n: int, seed: int = 0, centres: int = 50) -> np.ndarray:
    """int8 vectors in the AEF encoding around a few directions, so k-means has structure to find."""
    c = np.random.default_rng(0).normal(size=(centres, 64))  # the same directions for every sample
    rng = np.random.default_rng(seed)
    x = c[rng.integers(0, centres, n)] + 0.15 * rng.normal(size=(n, 64))
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    q = np.sign(x) * np.sqrt(np.abs(x)) * 127.5  # inverse of the README's de-quantisation (earthgrep.aef.quantise)
    return np.clip(np.rint(q), -127, 127).astype(np.int8)


def write_data(d: Path, n_train: int, n_hold: int, cells_for_coverage: int | None = None) -> None:
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / "train.npy", fake_cells(n_train, 1))
    np.save(d / "holdout.npy", fake_cells(n_hold, 2))
    cells = cells_for_coverage if cells_for_coverage is not None else n_train + n_hold
    meta = {"region": "NL", "year": 2025, "newest_year_in_index": 2025, "level_m": 40, "cells": cells,
            "train_cells": n_train, "holdout_cells": n_hold}  # fmt: skip
    (d / "meta.json").write_text(json.dumps(meta))


def test_dequantise_gives_unit_rows():
    v = fake_cells(1000)
    n = np.linalg.norm(aefio.dequantise(v), axis=1)
    assert np.all(np.abs(n - 1) < 0.05)


def test_nearest_matches_brute_force():
    x = aefio.unit_rows(fake_cells(5000))
    c = x[:37]
    idx, cos = aefio.nearest(x, c)
    full = x @ c.T
    assert np.array_equal(idx, full.argmax(1))
    assert np.allclose(cos, full.max(1), atol=1e-6)


def test_zone_band():
    assert fetch.zone_band("31N") == (0.0, 6.0)
    assert fetch.zone_band("32N") == (6.0, 12.0)


def test_select_tiles_by_year_and_box():
    idx = {
        "path": np.array([f"{fetch.MIRROR}tge-labs/aef/v1/annual/{y}/31N/a.tiff" for y in (2024, 2025, 2025)]),
        "year": np.array([2024, 2025, 2025]),
        "utm_zone": np.array(["31N", "31N", "31N"]),
        "wgs84_west": np.array([4.0, 4.0, 20.0]),
        "wgs84_south": np.array([51.0, 51.0, 51.0]),
        "wgs84_east": np.array([5.0, 5.0, 21.0]),
        "wgs84_north": np.array([52.0, 52.0, 52.0]),
    }
    tiles = fetch.select_tiles(idx, 2025, fetch.bounds(fetch.outline()))
    assert len(tiles) == 1
    assert tiles[0]["url"].startswith(fetch.MIRROR_HTTPS)


def test_outline_is_the_netherlands():
    w, s, e, n = fetch.bounds(fetch.outline())
    assert 3.0 < w < 3.5
    assert 50.5 < s < 51.0
    assert 7.0 < e < 7.4
    assert 53.4 < n < 53.8


def test_validate_passes_good_data(tmp_path):
    write_data(tmp_path / "data", 20_000, 10_000, cells_for_coverage=23_000_000)
    validate.main(["--data", str(tmp_path / "data"), "--out", str(tmp_path / "v"), "--min-cells", "10000"])
    assert json.loads((tmp_path / "v" / "validation.json").read_text())["passed"]


def test_validate_fails_on_missing_tiles(tmp_path):
    write_data(tmp_path / "data", 20_000, 10_000)  # 30,000 cells x 0.0016 km2 is far from the Netherlands
    with pytest.raises(SystemExit):
        validate.main(["--data", str(tmp_path / "data"), "--out", str(tmp_path / "v"), "--min-cells", "10000"])
    report = json.loads((tmp_path / "v" / "validation.json").read_text())
    assert report["failed"] == ["covers_the_netherlands"]


def test_kmeans_objective_rises():
    x = aefio.unit_rows(fake_cells(20_000))
    cents, hist = train.train(x, 64, seed=0, max_iter=10, tol=1e-6)
    assert cents.shape == (64, 64)
    assert np.allclose(np.linalg.norm(cents, axis=1), 1, atol=1e-5)
    assert hist[-1]["objective"] >= hist[0]["objective"]


def test_train_then_evaluate(tmp_path):
    write_data(tmp_path / "data", 20_000, 5_000)
    model = tmp_path / "model"
    # "-k" with one dash, as SageMaker passes 1-letter hyperparameters
    train.main(["--data", str(tmp_path / "data"), "--model-dir", str(model), "-k", "64", "--sample-size", "10000",
                "--wandb-secret", ""])  # fmt: skip
    m = json.loads((model / "model.json").read_text())
    assert m["k"] == 64
    assert m["year"] == 2025
    assert m["wandb_url"] is None
    packed = tmp_path / "packed"  # as SageMaker hands it to the Evaluate step
    packed.mkdir()
    with tarfile.open(packed / "model.tar.gz", "w:gz") as t:
        for name in ("centroids.npy", "model.json"):
            t.add(model / name, arcname=name)
    evaluate.main(["--model", str(packed), "--data", str(tmp_path / "data"), "--out", str(tmp_path / "e")])
    ev = json.loads((tmp_path / "e" / "evaluation.json").read_text())
    assert ev["mean_cosine"] > 0.9
    assert ev["holdout_cells"] == 5_000


def test_scope_sample_picks_tiles_inside_the_boxes():
    idx = {
        "path": np.array([f"{fetch.MIRROR}tge-labs/aef/v1/annual/2025/x/{i}.tiff" for i in range(4)]),
        "year": np.array([2025, 2025, 2025, 2024]),
        "utm_zone": np.array(["18N", "32N", "50N", "18N"]),
        "wgs84_west": np.array([-75.0, 9.0, 116.0, -75.0]),  # New York, Germany, China (outside), New York 2024
        "wgs84_south": np.array([40.0, 50.0, 39.0, 40.0]),
        "wgs84_east": np.array([-74.0, 10.0, 117.0, -74.0]),
        "wgs84_north": np.array([41.0, 51.0, 40.0, 41.0]),
    }
    tiles, candidates = fetch.select_scope_tiles(idx, 2025, "americas-europe", 10, seed=0)
    assert candidates == 2
    assert sorted(t["zone"] for t in tiles) == ["18N", "32N"]
    one, _ = fetch.select_scope_tiles(idx, 2025, "americas-europe", 1, seed=0)
    assert len(one) == 1


def test_validate_sample_checks_tiles_not_coverage(tmp_path):
    d = tmp_path / "data"
    write_data(d, 20_000, 10_000)
    meta = json.loads((d / "meta.json").read_text())
    meta |= {"scope": "americas-europe", "region": "americas-europe-sample"}
    meta |= {"tiles_selected": 10, "tiles_with_cells": 9}
    (d / "meta.json").write_text(json.dumps(meta))
    validate.main(["--data", str(d), "--out", str(tmp_path / "v"), "--min-cells", "10000"])
    report = json.loads((tmp_path / "v" / "validation.json").read_text())
    assert report["passed"]
    assert "covers_the_netherlands" not in report["checks"]
    meta["tiles_with_cells"] = 3
    (d / "meta.json").write_text(json.dumps(meta))
    with pytest.raises(SystemExit):
        validate.main(["--data", str(d), "--out", str(tmp_path / "v"), "--min-cells", "10000"])


def test_nearest_in_parallel_chunks_matches_brute_force(monkeypatch):
    monkeypatch.setattr(aefio, "SCORES", 300 * 37)  # 300-row chunks: many chunks, run on a thread pool
    x = aefio.unit_rows(fake_cells(5000))
    c = x[:37]
    idx, cos = aefio.nearest(x, c)
    full = x @ c.T
    assert np.array_equal(idx, full.argmax(1))
    assert np.allclose(cos, full.max(1), atol=1e-6)
