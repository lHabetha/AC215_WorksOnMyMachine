"""The change-store build (earthgrep_search.history.build) end to end on synthetic multi-year layers."""

import json

import numpy as np

from earthgrep.aef import DIM, decode, quantise
from earthgrep_search.history import build
from earthgrep_search.history.__main__ import main

YEARS = build.YEARS


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def make_layers(root, writer, n: int = 4000, changed: float = 0.3) -> dict:
    """Two regions; `changed` of the cells get a new vector from 2021 on (a different place type), the rest jitter."""
    rng = np.random.default_rng(5)
    per_year: dict[int, dict] = {y: {} for y in YEARS}
    truth = {}
    for ri, name in enumerate(("AA-1", "AA-2")):
        ids = (np.arange(n, dtype=np.uint64) * 3 + ri * 10_000_000).astype(np.uint64)
        base = unit(rng.normal(size=(n, DIM)))
        after = unit(rng.normal(size=(n, DIM)))
        sel = rng.random(n) < changed
        vec = {}
        for y in YEARS:
            v = unit((np.where(sel[:, None], after, base) if y >= 2021 else base) + 0.01 * rng.normal(size=(n, DIM)))
            vec[y] = quantise(v)
            per_year[y][name] = (ids, vec[y])
        newest = decode(vec[YEARS[-1]])
        mincos = np.min([np.einsum("ij,ij->i", decode(vec[y]), newest) for y in YEARS[:-1]], axis=0)
        truth[name] = {"ids": ids, "vec": vec, "kept": np.sort(ids[mincos < 0.90])}
    for y, regions in per_year.items():
        writer(root, y, regions)
    return truth


def test_build_end_to_end(tmp_path, year_layer_writer):
    truth = make_layers(tmp_path, year_layer_writer)
    out, scratch = tmp_path / "out", tmp_path / "scratch"
    argv = ["build", str(tmp_path), "--out", str(out), "--scratch", str(scratch), "--coarse", "8", "--fine", "4"]
    argv += ["--dims", "16", "--sample", "2000", "--workers", "2", "--threads", "3", "--chunk", "97"]
    main(argv)
    st = scratch / "store"
    m = json.loads((st / "manifest.json").read_text())
    k = m["k"]
    assert k == 32
    centroids = np.fromfile(st / "centroids.f16", "<f2").reshape(k, len(YEARS), DIM).astype(np.float32)
    radius = np.fromfile(st / "radius.f32", "<f4").reshape(k, len(YEARS))
    counts = np.fromfile(st / "counts.u64", "<u8")
    assert counts.sum() == m["rows_total"]
    for name, t in truth.items():
        rows = m["regions"][name]["rows"]
        ids = np.fromfile(st / f"{name}.ids", "<u8")
        assert rows == len(t["kept"]) == len(ids)
        assert np.array_equal(np.sort(ids), t["kept"])  # exactly the changed cells
        mincos = np.fromfile(st / f"{name}.mincos", "<f2")
        assert len(mincos) == rows
        assert (mincos < 0.90).all()
        clusters = np.fromfile(st / f"{name}.clusters", "<u8").reshape(-1, 3).astype(np.int64)
        assert clusters[:, 2].sum() == rows
        assert np.array_equal(clusters[:, 1], np.concatenate([[0], np.cumsum(clusters[:, 2])[:-1]]))
        cl = np.repeat(clusters[:, 0], clusters[:, 2])
        where = np.searchsorted(t["ids"], ids)  # synthetic ids are sorted
        for y, year in enumerate(YEARS):
            v = np.fromfile(st / f"{name}.{year}", np.int8).reshape(rows, DIM)
            assert np.array_equal(v, t["vec"][year][where])  # rows aligned across years
            # the radius bound holds for every member and a random query
            q = unit(np.random.default_rng(y).normal(size=DIM)).astype(np.float32)
            gap = np.abs(decode(v) @ q - centroids[cl, y] @ q)
            assert (gap <= radius[cl, y] + 1e-6).all()
    # changed cells form clusters of their own: the 2017 -> 2025 centroid change separates them from stable ones
    summary = json.loads((out / "summary.json").read_text())
    assert summary["rows_total"] == sum(len(t["kept"]) for t in truth.values())
    # rerun: everything is reused
    main(argv)


def test_nearest_and_kmeans():
    rng = np.random.default_rng(0)
    centres = np.array([[0, 0], [10, 0], [0, 10]], np.float32)
    x = np.concatenate([c + rng.normal(size=(200, 2)) for c in centres]).astype(np.float32)
    c = build.kmeans(x, 3, 20, rng)
    lab = build.nearest(x, c)
    assert len(np.unique(lab)) == 3
    assert all(len(np.unique(lab[i * 200 : (i + 1) * 200])) == 1 for i in range(3))


def test_fast_decode_matches_aef_decode():
    rng = np.random.default_rng(2)
    v = rng.integers(-128, 128, size=(5000, DIM), dtype=np.int8)
    v[:10, 0] = -128  # masked
    v[10:12] = 0  # all zero
    got, want = build.decode(v), decode(v)
    assert got.dtype == np.float32
    assert np.abs(got - want).max() < 1e-6
    assert not got[:12].any()
    assert np.abs(build.decode(v.reshape(50, 100, DIM)) - want.reshape(50, 100, DIM)).max() < 1e-6


def test_select_missing_cells_and_resume_from_copied_sel(tmp_path, year_layer_writer):
    """A cell missing in an older year keeps its newest vector there; sel/ copied back (as vm.sh does from S3) is
    reused, and a region whose files are incomplete is selected again."""
    rng = np.random.default_rng(9)
    n = 3000
    ids = np.arange(n, dtype=np.uint64) * 5 + 1
    vec = {y: quantise(unit(rng.normal(size=(n, DIM)))) for y in YEARS}  # every cell changes
    gone = np.zeros(n, bool)
    gone[::7] = True
    for y in YEARS:
        rows = ~gone if y == 2019 else np.ones(n, bool)
        year_layer_writer(tmp_path, y, {"AA-1": (ids[rows], vec[y][rows]), "AA-2": (ids, vec[y])})
    out, scratch = tmp_path / "out", tmp_path / "scratch"
    argv = ["build", str(tmp_path), "--out", str(out), "--scratch", str(scratch), "--select-only", "--chunk", "50"]
    argv += ["--workers", "2", "--threads", "2"]
    main(argv)
    sel = scratch / "sel"
    res = json.loads((sel / "AA-1.json").read_text())
    assert res["missing_some_year"] == int(gone.sum())
    assert res["kept"] == n
    got = np.fromfile(sel / "AA-1.2019", np.int8).reshape(n, DIM)
    assert np.array_equal(got[gone], vec[YEARS[-1]][gone])  # the newest vector stands in
    assert np.array_equal(got[~gone], vec[2019][~gone])
    assert np.array_equal(np.fromfile(sel / "AA-1.ids", "<u8"), ids)
    # resume: AA-2 loses a year file (an interrupted copy), AA-1 stays
    (sel / "AA-2.2020").unlink()
    stamp = (sel / "AA-1.2017").stat().st_mtime_ns
    assert build.selected_ok(sel, "AA-2", 0.90, YEARS) is None
    assert build.selected_ok(sel, "AA-1", 0.95, YEARS) is None  # another tau
    main(argv)
    assert (sel / "AA-1.2017").stat().st_mtime_ns == stamp
    assert build.selected_ok(sel, "AA-2", 0.90, YEARS) is not None
    assert not list(sel.glob(".*"))  # no temporary files left


def test_build_from_several_layer_roots(tmp_path, year_layer_writer):
    """--layer-roots (recluster, 26 Nov 2026): a new newest year in one root, the added region's older years in a
    supplement root, the old regions' older years in index/. Regions are those of the newest year: a region only in
    the old builds (AA-2, a dropped country) is left out; the added one (AA-3) is joined across its two roots."""
    rng = np.random.default_rng(3)
    n = 2000
    data = {}
    for ri, name in enumerate(("AA-1", "AA-2", "AA-3")):
        ids = (np.arange(n, dtype=np.uint64) * 3 + ri * 10_000_000).astype(np.uint64)
        data[name] = (ids, {y: quantise(unit(rng.normal(size=(n, DIM)))) for y in YEARS})  # every cell changes
    newest = YEARS[-1]
    for y in YEARS:
        old = {r: (data[r][0], data[r][1][y]) for r in ("AA-1", "AA-2")}
        year_layer_writer(tmp_path, y, old)  # index/: the live builds, every year
        if y == newest:
            year_layer_writer(tmp_path / "rc", y, {r: (data[r][0], data[r][1][y]) for r in ("AA-1", "AA-3")})
        else:
            year_layer_writer(tmp_path / "supp", y, {"AA-3": (data["AA-3"][0], data["AA-3"][1][y])})
    out, scratch = tmp_path / "out", tmp_path / "scratch"
    argv = ["build", str(tmp_path), "--out", str(out), "--scratch", str(scratch), "--coarse", "4", "--fine", "2"]
    argv += ["--dims", "8", "--sample", "1000", "--workers", "2", "--threads", "2"]
    argv += ["--layer-roots", "rc/index", "supp/index", "index"]
    main(argv)
    st = scratch / "store"
    m = json.loads((st / "manifest.json").read_text())
    assert sorted(m["regions"]) == ["AA-1", "AA-3"]
    assert m["sources"]["roots"] == ["rc/index", "supp/index", "index"]
    for name in ("AA-1", "AA-3"):
        ids0, vec = data[name]
        ids = np.fromfile(st / f"{name}.ids", "<u8")
        assert len(ids) == n
        where = np.searchsorted(ids0, ids)
        for year in YEARS:
            v = np.fromfile(st / f"{name}.{year}", np.int8).reshape(n, DIM)
            assert np.array_equal(v, vec[year][where])
