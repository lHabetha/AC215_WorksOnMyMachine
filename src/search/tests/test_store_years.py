"""Which change queries the change store answers (app._store_years). 27 Nov 2026: the recluster store's manifest lists
its sources as {"roots": [...], "builds": [...]} (history/build.py --layer-roots), and reading the roots as layer keys
sent every change query to the exact path, which is off on the box (501 "no change store")."""

from types import SimpleNamespace

from earthgrep_search.app import V1ChangeRequest, _store_source_keys, _store_years

YEARS = list(range(2017, 2026))
PER_YEAR = {str(y): f"index/l40-{y}/aef-v1-{y}-l40-k65536-ae-x" for y in YEARS}
ROOTS = {
    "roots": ["history/recluster/2025-v3/index", "index", "history/recluster/supp/index"],
    "builds": ["history/recluster/2025-v3/index/l40-2025/b"] + [f"index/l40-{y}/b" for y in YEARS[:-1]],
}


def _st(sources: dict) -> SimpleNamespace:
    return SimpleNamespace(history=SimpleNamespace(manifest={"sources": sources}, years=YEARS))


def _req(a: str, b: str) -> V1ChangeRequest:
    return V1ChangeRequest(vector=[1.0] + [0.0] * 63, layer_from=a, layer_to=b, line_from=0.1, line_to=0.1)


def test_store_answers_both_manifest_shapes():
    for sources in (PER_YEAR, ROOTS):
        assert _store_years(_st(sources), _req("l40-2019", "l40-2025")) == (2019, 2025)


def test_store_does_not_answer_other_resolutions_or_years():
    for sources in (PER_YEAR, ROOTS):
        assert _store_years(_st(sources), _req("l320-2019", "l320-2025")) is None
        assert _store_years(_st(sources), _req("l40-2016", "l40-2025")) is None


def test_source_keys():
    assert _store_source_keys({"sources": ROOTS}) == ROOTS["builds"]
    assert _store_source_keys({"sources": PER_YEAR}) == list(PER_YEAR.values())
    assert _store_source_keys({}) == ["?"]  # no sources: the store answers nothing (all() of [] would be True)
    assert _store_years(SimpleNamespace(history=None), _req("l40-2019", "l40-2025")) is None
