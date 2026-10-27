"""Cluster-tagging sample (tagsample.py): quotas that prefer regions with sharp imagery, and ids and centres read
from a small synthetic index build."""

import json

import numpy as np
import pyarrow.parquet as pq
import pytest

from earthgrep.grid import cell_at, pack, unpack
from earthgrep_tools import tagsample
from earthgrep_tools.__main__ import main


def test_allocate_is_proportional_and_capped():
    assert tagsample.allocate(np.array([30, 10]), 40).tolist() == [30, 10]
    assert tagsample.allocate(np.array([300, 100]), 40).tolist() == [30, 10]
    q = tagsample.allocate(np.array([1, 1000, 3]), 40)
    assert q.sum() == 40
    assert (q <= [1, 1000, 3]).all()
    assert tagsample.allocate(np.array([5, 5]), 40).tolist() == [5, 5]  # fewer cells than asked for


def test_quotas_prefer_sharp_regions():
    sharp = np.array([True, False])
    assert tagsample.quotas(np.array([500, 9500]), sharp, 40).tolist() == [40, 0]  # 5 % sharp: all from there
    assert tagsample.quotas(np.array([20, 9980]), sharp, 40).tolist() == [0, 40]  # 0.2 %: too few, proportional
    assert tagsample.quotas(np.array([25, 100]), sharp, 40).tolist() == [25, 15]  # all sharp cells, then top up
    assert tagsample.quotas(np.array([0, 0]), sharp, 40).tolist() == [0, 0]


def test_region_source_is_the_sharpest_cover():
    names = ["naip", "de_by", "cbers4a", "sentinel2"]
    assert tagsample.region_source("US-MA", names) == ("naip", 0.6)
    assert tagsample.region_source("DE-BY", names) == ("de_by", 0.4)
    assert tagsample.region_source("BR-SP", names) == ("cbers4a", 2.0)
    assert tagsample.region_source("CA-YT", names) == ("sentinel2", 10.0)


def _cells(epsg: int, x0: float, y0: float, n: int) -> list[int]:
    return [pack(cell_at(epsg, 40, x0 + 40 * i, y0)) for i in range(n)]


def write_build(path, shards: dict[str, list[list[int]]], k: int) -> None:
    """A build in the index format: per region and cluster, int8 vectors then uint64 ids."""
    for region, blocks in shards.items():
        off, data = [], bytearray()
        for ids in blocks:
            off.append((len(data), len(ids)))
            data += np.zeros((len(ids), 64), np.int8).tobytes() + np.array(ids, "<u8").tobytes()
        (path / f"{region}.bin").write_bytes(bytes(data))
        np.array(off, "<u8").tofile(path / f"{region}.offsets")
    (path / "manifest.json").write_text(json.dumps({"build_id": "t", "k": k, "regions": list(shards)}))


@pytest.fixture
def build(tmp_path):
    ma = _cells(32619, 330_000, 4_690_000, 50)  # Boston area, UTM 19N
    yt = _cells(32608, 500_000, 6_730_000, 500)  # Whitehorse area, UTM 8N
    write_build(tmp_path, {"US-MA": [ma[:30], ma[30:]], "CA-YT": [yt[:450], yt[450:]]}, k=2)
    return tmp_path


def test_sample_reads_real_ids_and_centres(build):
    names = ["naip", "sentinel2"]
    few = tagsample.sample(build, names, per_cluster=40, seed=1).to_pylist()
    c1 = [r for r in few if r["cluster"] == 1]
    assert sum(r["region"] == "US-MA" for r in c1) == 20  # every sharp cell, topped up from the Yukon
    assert sum(r["region"] == "CA-YT" for r in c1) == 20

    t = tagsample.sample(build, ["naip", "sentinel2"], per_cluster=10, seed=1).to_pylist()
    c0 = [r for r in t if r["cluster"] == 0]
    assert len(c0) == 10
    assert {r["region"] for r in c0} == {"US-MA"}  # 30 of 480 cells (6 %) have NAIP: all ten from there
    assert {r["source"] for r in c0} == {"naip"}
    assert len({r["cell_id"] for r in c0}) == 10
    sh = tagsample.load_shards(build)
    ma_ids = set(tagsample.read_ids(sh, 0, 0, np.arange(30)).tolist())
    assert {r["cell_id"] for r in c0} <= ma_ids
    r = c0[0]
    assert unpack(r["cell_id"]).epsg == 32619
    assert -71.2 < r["lon"] < -70.9
    assert 42.2 < r["lat"] < 42.5
    c1 = [r for r in t if r["cluster"] == 1]
    assert len(c1) == 10
    assert {r["region"] for r in c1} == {"US-MA"}  # 20 sharp cells (29 %): more than enough for 10


def test_cli_writes_parquet(build, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EARTHGREP_IMAGERY_SOURCES", "naip,sentinel2")
    out = tmp_path / "s.parquet"
    assert main(["tag-sample", str(build), "--out", str(out), "--per-cluster", "5"]) == 0
    t = pq.read_table(out)
    assert t.num_rows == 10
    assert t.schema.field("cell_id").type == "uint64"
    assert json.loads(capsys.readouterr().out)["by_source"] == {"naip": 10}
