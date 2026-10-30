import pytest
from pydantic import ValidationError

from earthgrep import search_v2 as sv


def test_scan_rule() -> None:
    assert sv.scan_cells(sv.ScanRule.base, 1_800_000) == 1_800_000  # Rhode Island: every cell
    assert sv.scan_cells(sv.ScanRule.base, 13_000_000) == 6_000_000  # Massachusetts: n
    assert sv.scan_cells(sv.ScanRule.base, 4_900_000_000) == 29_400_000  # contiguous US: 0.6 %
    assert sv.scan_cells(sv.ScanRule.lr, 430_000_000) == 17_200_000  # Texas: 4 %
    assert sv.scan_cells(sv.ScanRule.lr, 27_000_000_000) == 200_000_000  # all countries: cap
    assert sv.scan_cells(sv.ScanRule.lr, 13_000_000) == 6_000_000


def test_search_request() -> None:
    r = sv.SearchV2Request(vector=[0.1] * 64, scope_id="sc1", k_sites=500, scan_rule=sv.ScanRule.base)
    assert r.v2
    assert not sv.SearchV2Request(vector=[0.1] * 64).v2
    with pytest.raises(ValidationError):
        sv.SearchV2Request(vector=[0.0] * 64)
    with pytest.raises(ValidationError):
        sv.SearchV2Request(vector=[0.1] * 64, k_sites=501)


def test_lr_request_needs_a_yes_and_response_has_65_numbers() -> None:
    no = sv.LabelledPlace(cell_ids=[1], y=-1, weight=1)
    with pytest.raises(ValidationError):
        sv.LrRequest(anchor=[0.1] * 64, places=[no])
    yes = sv.LabelledPlace(cell_ids=list(range(20)), y=1, weight=0.5)
    assert sv.LrRequest(anchor=[0.1] * 64, places=[yes, no]).background.n == 20_000
    with pytest.raises(ValidationError):
        sv.LabelledPlace(cell_ids=list(range(21)), y=1, weight=1)
    stats: dict[str, object] = {
        "layer": "l40-2025",
        "mode": "clusters",
        "regions": ["US-MA"],
        "cells_scanned": 6,
        "clusters_probed": 1,
    }
    stats |= {"ms": 1.0, "build_id": "b", "processes": 4}  # extra MS2 fields are kept
    resp = sv.LrResponse.model_validate(
        {
            "sites": [],
            "direction": [0.0] * 65,
            "fit": {"gamma": 1, "b": 0, "c": 1, "positives": 1, "negatives": 1, "background": 10},
            "stats": stats,
            "timings": {"read_ms": 1, "fit_ms": 1, "scan_ms": 1, "total_ms": 3},
        }
    )
    assert resp.stats.model_dump()["processes"] == 4


def test_scope_create_needs_a_polygon() -> None:
    with pytest.raises(ValidationError):
        sv.ScopeCreate(geometry={"type": "Point", "coordinates": [0, 0]})
