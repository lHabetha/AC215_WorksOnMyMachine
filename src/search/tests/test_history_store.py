"""Change queries over the change store (earthgrep_search.history.store) against brute force over the same store
files, on a store built from synthetic 9-year layers; plus /v1/change answering from the store."""

import json
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from earthgrep.aef import DIM, decode, quantise
from earthgrep.grid import Cell, pack
from earthgrep_search.app import app
from earthgrep_search.change import Condition
from earthgrep_search.history.__main__ import main
from earthgrep_search.history.build import YEARS
from earthgrep_search.history.store import HistoryStore

TOKEN = {"X-Internal-Token": "test-token"}


def unit(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


@pytest.fixture(scope="module")
def store_dir(tmp_path_factory, year_layer_writer_module):
    """Three regions; 40 % of the cells turn into one of three place types from a random year on, or stop being one."""
    root = tmp_path_factory.mktemp("hist")
    rng = np.random.default_rng(11)
    types = unit(rng.normal(size=(3, DIM)))
    per_year: dict[int, dict] = {y: {} for y in YEARS}
    for ri, (name, n) in enumerate((("AA-1", 3000), ("AA-2", 2000), ("BB-1", 2500))):
        # real 40 m cell ids (UTM zone 19N, as tests/conftest.py), so sites can be drawn
        ids = np.array([pack(Cell(19, False, 40, 112_640 + 200 * ri + i // 100, 6_400 + i % 100)) for i in range(n)])
        ids = ids.astype(np.uint64)
        base = unit(rng.normal(size=(n, DIM)))
        changes = rng.random(n) < 0.4
        when = rng.integers(2018, 2026, n)
        kind = rng.integers(0, 3, n)
        back = rng.random(n) < 0.5  # half of them were the place type until `when`, and are not any more
        for y in YEARS:
            now = changes & ((y >= when) != back)
            v = np.where(now[:, None], unit(0.4 * base + types[kind]), base)
            per_year[y][name] = (ids, quantise(unit(v + 0.02 * rng.normal(size=(n, DIM)))))
    for y, regions in per_year.items():
        year_layer_writer_module(root, y, regions)
    scratch = root / "scratch"
    argv = ["build", str(root), "--out", str(root / "out"), "--scratch", str(scratch), "--coarse", "6"]
    argv += ["--fine", "5", "--dims", "16", "--sample", "3000", "--workers", "2", "--threads", "2", "--chunk", "128"]
    main(argv)
    return scratch / "store", types


def brute(st: HistoryStore, q: np.ndarray, yf: int, yt: int, regions: list[str]) -> dict:
    out = {}
    for r in regions:
        ids = np.asarray(st.column(r, "ids"))
        sf = decode(np.asarray(st.column(r, str(yf)))) @ q
        s_t = decode(np.asarray(st.column(r, str(yt)))) @ q
        for i, a, b in zip(ids.tolist(), sf.tolist(), s_t.tolist(), strict=True):
            out[i] = (a, b)
    return out


@pytest.mark.parametrize("direction", ["gained", "lost"])
def test_store_change_equals_brute_force(store_dir, direction):
    path, types = store_dir
    st = HistoryStore([path], threads=3)
    assert st.years == list(YEARS)
    q = types[1].astype(np.float32)
    every = brute(st, q, 2019, 2024, st.regions)
    lf, lt = 0.5, 0.5
    if direction == "gained":
        want = {i: b - a for i, (a, b) in every.items() if b >= lt and a < lf}
    else:
        want = {i: a - b for i, (a, b) in every.items() if a >= lf and b < lt}
    assert len(want) > 20
    kw = {"direction": direction, "line_from": lf, "line_to": lt, "top_cells": 10**6}
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=10**9, **kw)
    assert res.stats["exact"]
    assert not res.stats["capped"]
    assert sorted(res.ids.tolist()) == sorted(want)
    got = dict(zip(res.ids.tolist(), res.change.tolist(), strict=True))
    assert max(abs(got[i] - want[i]) for i in want) < 1e-5
    assert list(res.change) == sorted(res.change, reverse=True)

    # top cells only: the bound stops the scan early and the answer is still the brute-force top
    top = 15
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=10**9, **(kw | {"top_cells": top}))
    best = sorted(want.values(), reverse=True)[:top]
    assert np.allclose(sorted(res.change.tolist(), reverse=True), best, atol=1e-5)
    assert res.stats["exact"]

    # a row budget: capped, fewer rows read
    res = st.change(q, 2019, 2024, ["ALL"], max_rows=1500, **kw)
    assert res.stats["capped"]
    assert not res.stats["exact"]
    assert res.stats["cells_scanned"] < sum(st.rows.values())


def test_store_regions_and_conditions(store_dir):
    path, types = store_dir
    st = HistoryStore([path], threads=2)
    q = types[0].astype(np.float32)
    kw = {"direction": "gained", "line_from": 0.5, "line_to": 0.5, "max_rows": 10**9, "top_cells": 10**6}
    res = st.change(q, 2018, 2025, ["AA"], **kw)
    assert set(res.regions) <= {"AA-1", "AA-2"}
    every = brute(st, q, 2018, 2025, ["AA-1", "AA-2"])
    assert len(res.ids) == sum(1 for a, b in every.values() if b >= 0.5 and a < 0.5)
    with pytest.raises(KeyError):
        st.change(q, 2018, 2025, ["ZZ"], **kw)
    # a condition on the earlier year: it was not type 2 either
    c = Condition(types[2].astype(np.float32), "from", max=0.3)
    cres = st.change(q, 2018, 2025, ["AA-1"], conditions=(c,), **kw)
    v18 = decode(np.asarray(st.column("AA-1", "2018")))
    ids = np.asarray(st.column("AA-1", "ids"))
    cond = dict(zip(ids.tolist(), (v18 @ types[2]).tolist(), strict=True))
    assert len(cres.ids) > 0
    assert all(cond[i] < 0.3 for i in cres.ids.tolist())
    assert np.allclose(cres.conditions[:, 0], [cond[i] for i in cres.ids.tolist()], atol=1e-5)


def test_store_split_over_two_dirs(store_dir, tmp_path):
    """Files found in the first directory that has them (NVMe + an extra disk)."""
    path, types = store_dir
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    for f in path.iterdir():
        dst = (b if f.name.endswith((".2017", ".2018", ".2019")) else a) / f.name
        dst.symlink_to(f)
    st = HistoryStore([a, b])
    one = HistoryStore([path])
    q = types[1].astype(np.float32)
    kw = {"direction": "gained", "line_from": 0.5, "line_to": 0.5, "max_rows": 10**9, "top_cells": 100}
    assert st.change(q, 2017, 2023, ["ALL"], **kw).ids.tolist() == one.change(q, 2017, 2023, ["ALL"], **kw).ids.tolist()


def test_v1_change_from_store(monkeypatch, tmp_path, store_dir):
    path, types = store_dir
    monkeypatch.setenv("EARTHGREP_INDEX_DIR", str(tmp_path / "no-index"))
    monkeypatch.setenv("EARTHGREP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("EARTHGREP_WORKERS", "1")
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "test-token")
    monkeypatch.setenv("EARTHGREP_HISTORY_DIRS", json.dumps([str(path)]))
    monkeypatch.delenv("EARTHGREP_CHANGE", raising=False)
    q = types[1].astype(np.float32)
    body = {
        "vector": q.tolist(),
        "layer_from": "l40-2019",
        "layer_to": "l40-2024",
        "line_from": 0.5,
        "line_to": 0.5,
        "regions": ["ALL"],
        "k_sites": 5,
    }
    with TestClient(app) as c:
        t0 = time.time()
        while c.app.state.search.history is None and time.time() - t0 < 30:
            time.sleep(0.05)
        r = c.post("/v1/change", json=body, headers=TOKEN)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["stats"]["mode"] == "store"
        assert out["stats"]["exact"] is True
        assert 1 <= len(out["sites"]) <= 5
        changes = [s["change"] for s in out["sites"]]
        assert changes == sorted(changes, reverse=True)
        s0 = out["sites"][0]
        assert s0["score_to"] >= 0.5 > s0["score_from"]
        # a resolution the store was not built from: exact path, off on this box
        r = c.post("/v1/change", json=body | {"layer_from": "l320-2019", "layer_to": "l320-2024"}, headers=TOKEN)
        assert r.status_code == 501
