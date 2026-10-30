"""LR timing check (CP4) on FakeSearch: request shape, concurrency, table and the exit code over the limit."""

import asyncio
import json
from pathlib import Path

import pytest

from earthgrep_agents.v2.evals import lr_timing
from earthgrep_agents.v2.evals.lr_timing import amain, lr_request, table, time_scope
from earthgrep_agents.v2.fakes import FakeSearch


def test_request_from_initial_round() -> None:
    fs = FakeSearch()
    req, ms = asyncio.run(lr_request(fs, "US-MA", lr_timing.direction()))
    assert ms >= 0
    first = fs.calls[0][1]
    assert first.scan_rule == "base"
    assert first.return_cells
    assert first.k_sites == 100
    ys = [p.y for p in req.places]
    assert ys.count(1) == 30
    assert ys.count(-1) == 30
    assert req.regions == ["US-MA"]
    assert len(req.anchor) == 64


def test_scope_id_and_concurrency() -> None:
    fs = FakeSearch()
    rows = asyncio.run(time_scope(fs, "scope:sc-1", concurrent=3))
    assert len(rows) == 3
    assert [c for c, _ in fs.calls].count("lr") == 3
    assert fs.calls[0][1].scope_id == "sc-1"
    assert all(r.ok(45) for r in rows)
    assert rows[0].cells_scanned > 0
    assert "OVER" not in table(rows, 45)
    assert "OVER" in table(rows, -1)


def test_amain_scopes() -> None:
    rows = asyncio.run(amain(FakeSearch(), ["US-RI", "US-MA,US-CT"], [1, 2], 45))
    want = [("US-RI", 1), ("US-RI", 2), ("US-RI", 2), ("US-MA,US-CT", 1), ("US-MA,US-CT", 2), ("US-MA,US-CT", 2)]
    assert [(r.scope, r.concurrent) for r in rows] == want


def test_main_exit_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import earthgrep_agents.v2.search_client as sc

    class Fake(FakeSearch):
        def __init__(self, *a: object, **k: object) -> None:
            super().__init__()

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(sc, "HttpSearchV2", Fake)
    out = tmp_path / "lr.json"
    assert lr_timing.main(["--url", "http://x", "--scope", "US-RI", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["rows"][0]["scope"] == "US-RI"
    assert lr_timing.main(["--url", "http://x", "--limit-s=-1"]) == 1
