import numpy as np
import pytest

from earthgrep_search.index import Scanner, load_build, plan, resolve_build_dir
from earthgrep_search.remote import LocalStore, Mirror, TooMuchData, _runs, newest_builds


def test_runs_merge_close_blocks():
    starts = np.array([0, 100, 1000, 5000])
    ends = np.array([50, 200, 1100, 5100])
    assert _runs(starts, ends, max_gap=100) == [(0, 2, 0, 200), (2, 3, 1000, 1100), (3, 4, 5000, 5100)]
    assert _runs(starts, ends, max_gap=10_000) == [(0, 4, 0, 5100)]


def test_newest_builds(tmp_path, index_writer):
    index_writer(tmp_path / "index", layer="l40-2017")
    (tmp_path / "index" / "l40-2017" / "zz-unfinished").mkdir()  # no manifest yet: skipped
    (tmp_path / "index" / "not-a-layer").mkdir()
    assert newest_builds(LocalStore(tmp_path)) == {"l40-2017": "test-k16-build"}


def test_mirror_scans_like_the_original(tmp_path, index_writer):
    original = load_build(index_writer(tmp_path / "store" / "index", layer="l40-2017"), "l40-2017")
    mirror = Mirror(LocalStore(tmp_path / "store"), tmp_path / "mirror", "l40-2017", "test-k16-build", threads=4)
    path = mirror.materialize()
    assert resolve_build_dir(tmp_path / "mirror", "l40-2017") == path
    build = load_build(path, "l40-2017")
    assert build.cells == original.cells
    assert not (path / "US-AA.bin").read_bytes().strip(b"\0")  # sparse: nothing downloaded yet

    rng = np.random.default_rng(3)
    q = rng.normal(size=64).astype(np.float32)
    q /= np.linalg.norm(q)
    p = plan(build, q, build.region_index(["US"]), scan_fraction=0.3, min_cells=0)
    assert not p.exact
    stats = mirror.fetch(build, p)
    assert stats["requests"] > 0
    assert mirror.fetch(build, p)["requests"] == 0  # cached

    got, _ = Scanner(build, 1).run(p, q[None, :], 50)
    want, _ = Scanner(original, 1).run(plan(original, q, p.regions, 0.3, 0), q[None, :], 50)
    for a, b in zip(got[0], want[0], strict=True):
        np.testing.assert_array_equal(a, b)

    # A new Mirror object (service restart) reuses what is on disk.
    again = Mirror(LocalStore(tmp_path / "store"), tmp_path / "mirror", "l40-2017", "test-k16-build")
    assert again.fetch(load_build(again.materialize(), "l40-2017"), p)["requests"] == 0


def test_fetch_cap(tmp_path, index_writer):
    index_writer(tmp_path / "store" / "index", layer="l40-2017")
    mirror = Mirror(LocalStore(tmp_path / "store"), tmp_path / "mirror", "l40-2017", "test-k16-build")
    build = load_build(mirror.materialize(), "l40-2017")
    p = plan(build, np.eye(64, dtype=np.float32)[0], build.region_index(["ALL"]), scan_fraction=1, min_cells=0)
    with pytest.raises(TooMuchData):
        mirror.fetch(build, p, max_bytes=1000)
    assert mirror.fetch(build, p, max_bytes=10**9)["requests"] > 0  # nothing was marked fetched by the refusal


def _open_fds() -> int:
    import os

    return len(os.listdir("/dev/fd"))


def test_download_closes_every_descriptor(tmp_path, index_writer, monkeypatch):
    """A file with several download jobs must not leak a descriptor per job (14 Dec 2026: ~22,000 left open on one
    file of the search box, then "Too many open files")."""
    index_writer(tmp_path / "store" / "index", layer="l40-2017")
    mirror = Mirror(LocalStore(tmp_path / "store"), tmp_path / "mirror", "l40-2017", "test-k16-build")
    build = load_build(mirror.materialize(), "l40-2017")
    p = plan(build, np.eye(64, dtype=np.float32)[0], build.region_index(["ALL"]), scan_fraction=1, min_cells=0)
    jobs: list = []
    download = mirror._download
    monkeypatch.setattr(mirror, "_download", lambda js: (jobs.extend(js), download(js))[1])
    mirror.fetch(build, p)
    assert jobs
    before = _open_fds()
    download(jobs * 5)  # five jobs per file, as a large region's file gets
    assert _open_fds() == before
