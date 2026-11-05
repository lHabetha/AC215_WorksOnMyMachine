"""Fixtures: a tiny synthetic index in the real file format (CI, offline) and the Rhode Island sample (`make sample`
on the index-build branch -> data/sample/index/l40-2024/<build>/; tests using it are skipped when it is missing)."""

import json
import os
import time
from pathlib import Path

import numpy as np
import pytest

from earthgrep.aef import DIM, quantise
from earthgrep.grid import Cell, pack

REPO = Path(__file__).resolve().parents[3]
SAMPLE_INDEX = Path(os.environ.get("EARTHGREP_TEST_SAMPLE_INDEX", REPO / "data" / "sample" / "index"))


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def write_index(
    root: Path, k: int = 16, cells: dict[str, int] | None = None, seed: int = 0, layer: str = "l40-2024"
) -> Path:
    """root/<layer>/<build>/ with one shard per region. Cells are random vectors around k centres, on a 40 m grid
    in UTM 19N (around Rhode Island), each region a separate block of rows. Returns the build directory."""
    cells = cells or {"US-AA": 3000, "US-BB": 1500, "US-NONE": 500}
    rng = np.random.default_rng(seed)
    centres = unit(rng.normal(size=(k, DIM))).astype(np.float32)
    build = root / layer / "test-k16-build"
    build.mkdir(parents=True)
    (build / "centroids.f32").write_bytes(centres.astype("<f4").tobytes())
    regions = {}
    row0 = 4_505_600 // 40
    for ri, (region, n) in enumerate(cells.items()):
        lab = rng.integers(k, size=n)
        vec = quantise(unit(centres[lab] + 0.3 * rng.normal(size=(n, DIM))))
        width = 100
        ids = np.array(
            [pack(Cell(19, False, 40, row0 + 200 * ri + i // width, 6_400 + i % width)) for i in range(n)],
            dtype=np.uint64,
        )
        order = np.argsort(lab, kind="stable")
        vec, ids, lab = vec[order], ids[order], lab[order]
        counts = np.bincount(lab, minlength=k)
        offsets = np.zeros((k, 2), np.uint64)
        pos = 0
        with open(build / f"{region}.bin", "wb") as f:
            start = 0
            for c in range(k):
                offsets[c] = (pos, counts[c])
                sl = slice(start, start + counts[c])
                f.write(vec[sl].tobytes())
                f.write(ids[sl].astype("<u8").tobytes())
                pos += int(counts[c]) * (DIM + 8)
                start += counts[c]
        (build / f"{region}.offsets").write_bytes(offsets.astype("<u8").tobytes())
        regions[region] = {"cells": n}
    manifest = {
        "build_id": "test-k16-build",
        "k": k,
        "level_m": 40,
        "regions": regions,
        "served_regions": [r for r in cells if r != "US-NONE"],
    }
    (build / "manifest.json").write_text(json.dumps(manifest))
    return build


@pytest.fixture
def index_writer():
    return write_index


def write_year_layer(
    root: Path, year: int, regions: dict[str, tuple[np.ndarray, np.ndarray]], k: int = 8, seed: int = 0
) -> None:
    """index/l40-<year>/b-<year>/ with one shard per region; cells sorted by a random cluster label per year, so the
    row order differs between years as in the real index."""
    build = root / "index" / f"l40-{year}" / f"b-{year}"
    build.mkdir(parents=True)
    rng = np.random.default_rng(seed + year)
    meta = {}
    for name, (ids, vecs) in regions.items():
        lab = rng.integers(k, size=len(ids))
        order = np.argsort(lab, kind="stable")
        ids, vecs, lab = ids[order], vecs[order], lab[order]
        counts = np.bincount(lab, minlength=k)
        offsets = np.zeros((k, 2), np.uint64)
        pos, start = 0, 0
        with open(build / f"{name}.bin", "wb") as f:
            for c in range(k):
                offsets[c] = (pos, counts[c])
                f.write(vecs[start : start + counts[c]].tobytes())
                f.write(ids[start : start + counts[c]].astype("<u8").tobytes())
                pos += int(counts[c]) * (DIM + 8)
                start += counts[c]
        (build / f"{name}.offsets").write_bytes(offsets.astype("<u8").tobytes())
        meta[name] = {"cells": len(ids)}
    (build / "manifest.json").write_text(json.dumps({"build_id": f"b-{year}", "k": k, "regions": meta}))


@pytest.fixture
def year_layer_writer():
    return write_year_layer


@pytest.fixture(scope="module")
def year_layer_writer_module():
    return write_year_layer


def wait_loaded(client, timeout: float = 30) -> dict:
    """Poll /health until the background loader has the index."""
    t0 = time.time()
    h: dict = {}
    while time.time() - t0 < timeout:
        h = client.get("/health").json()
        if h["loaded"]:
            return h
        time.sleep(0.05)
    raise AssertionError(f"index not loaded: {h}")


@pytest.fixture
def loaded():
    return wait_loaded


@pytest.fixture
def synthetic_index(tmp_path):
    write_index(tmp_path / "index")
    return tmp_path / "index"


def _sample_build() -> Path | None:
    from earthgrep_search.index import resolve_build_dir

    try:
        return resolve_build_dir(SAMPLE_INDEX, "l40-2024")
    except FileNotFoundError:
        return None


@pytest.fixture(scope="session")
def ri_build():
    path = _sample_build()
    if path is None:
        pytest.skip(f"Rhode Island sample index not found under {SAMPLE_INDEX} (make sample)")
    return path
