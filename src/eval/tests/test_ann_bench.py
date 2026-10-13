import json

import pytest

from earthgrep.testing import make_layer
from earthgrep_eval import ann_bench
from earthgrep_eval.__main__ import main
from earthgrep_index.layerview import LayerView


def test_benchmark_on_synthetic_layer(tmp_path):
    make_layer(tmp_path / "layer", size=48)
    layer = LayerView(tmp_path / "layer")
    res = ann_bench.run_benchmark(
        layer, tmp_path / "index", ["IVF{nlist},PQ16"], nprobes=[4, 256], reranks=[0, 10], ks=[10, 50], n_random=8
    )
    assert res["layer"]["valid_cells"] == layer.n_valid
    assert len(res["rows"]) == 4
    full = next(r for r in res["rows"] if r["nprobe"] == 256 and r["rerank"] == 10)
    assert full["recall"]["random"][10] == 1.0  # all lists probed + exact re-rank = exact answer
    assert res["queries"]["counts"] == {"prototype": 0, "seed": 0, "random": 8}  # no test-4 seeds in synthetic tiles
    assert set(full["p50_ms"]) == {10, 50}
    md = ann_bench.report_md(res)
    assert "random r@10" in md
    assert "Google DeepMind" in md


def test_cli_writes_report(tmp_path, monkeypatch):
    monkeypatch.setenv("EARTHGREP_DATA_DIR", str(tmp_path))
    make_layer(tmp_path / "layers/2024/l80", size=32)
    argv = ["ann", "--level", "80", "--factories", "IVF{nlist},SQ8", "--nprobe", "8", "--rerank", "0", "--k", "10"]
    assert main([*argv, "--queries", "4"]) == 0
    (run_dir,) = (tmp_path / "runs").iterdir()
    res = json.loads((run_dir / "results.json").read_text())
    assert res["rows"][0]["factory"] == "IVF{nlist},SQ8"
    assert (run_dir / "report.md").exists()


def test_registry_needs_labels(tmp_path, monkeypatch):
    monkeypatch.setenv("EARTHGREP_DATA_DIR", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="earthgrep_labels"):
        main(["registry", "--concept", "solar_farm", "--states", "TX"])
