from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from earthgrep import agent_schemas as a

NOW = datetime(2026, 10, 29, 20, 0, tzinfo=UTC)


def test_frozen_numbers() -> None:
    assert (a.DEFAULT_POTENTIAL, a.MAX_POTENTIAL, a.MAX_SHOWN, a.YEAR) == (100, 500, 250, 2025)
    assert (a.MESSAGE_WALL_S, a.WRAP_UP_S, a.MESSAGE_BUDGET_USD) == (1200, 1080, 2.0)
    assert a.MAX_REFINE_ROUNDS_PER_MESSAGE == 3
    assert a.MIN_EXAMPLES == 3
    assert a.LR_DIRECTION_DIM == 65
    assert a.layer_name(a.Resolution.m40) == "l40-2025"
    assert a.layer_name(320) == "l320-2025"


def test_check_scores_and_tiers() -> None:
    assert [lab.score for lab in a.CheckLabel] == [1.0, 0.5, 0.0, -0.5, -1.0]
    assert a.tier_of(None) is a.Tier.unchecked
    assert a.tier_of(a.CheckLabel.likely_no) is a.Tier.likely_no
    assert a.Tier.sure_no not in a.SHOW_TIERS[a.ShowFilter.default]
    assert a.SHOW_TIERS[a.ShowFilter.sure] == {a.Tier.sure_yes, a.Tier.likely_yes}
    assert a.TIER_ORDER[0] is a.Tier.sure_yes
    assert a.TIER_ORDER[-1] is a.Tier.sure_no


def _search(**kw: object) -> a.Search:
    base = {"id": a.new_id(), "chat_id": a.new_id(), "handle": a.search_handle(1), "title": "Golf courses"}
    return a.Search.model_validate(base | {"created_at": NOW, "updated_at": NOW} | kw)


def test_search_line() -> None:
    s = _search(resolution_m=40, rounds=2, shown=94)
    assert a.search_line(s, "MA") == "s1 Golf courses in MA · round 2 · 94 shown · 40 m · 2025"
    with pytest.raises(ValidationError):
        _search(handle="x1")
    with pytest.raises(ValidationError):
        _search(potential_results=501)


def test_round_direction_length() -> None:
    kw: dict[str, object] = {"id": a.new_id(), "search_id": a.new_id(), "n": 1, "scope_id": a.new_id()}
    kw |= {"resolution_m": 40, "potential_results": 100, "fingerprint": "f", "created_at": NOW}
    a.Round.model_validate(kw | {"type": "initial", "direction": [0.1] * 64})
    a.Round.model_validate(kw | {"type": "refine", "direction": [0.1] * 65})
    with pytest.raises(ValidationError):
        a.Round.model_validate(kw | {"type": "refine", "direction": [0.1] * 66})


def test_records_forbid_unknown_fields_events_allow_them() -> None:
    with pytest.raises(ValidationError):
        a.Budget(usd_left=1, s_left=2, refine_rounds_left=3, extra=1)  # ty: ignore[unknown-argument]
    d = a.ThinkingDelta.model_validate({"block": 0, "delta": "Looking", "later": True})
    assert d.model_dump()["later"] is True


def test_every_new_event_type_has_a_payload() -> None:
    assert set(a.EVENT_DATA) == set(a.EventType) - {a.EventType.status, a.EventType.error}
    reason = a.CantAnswerReason.too_few_cells
    final = a.FinalData(kind=a.FinalKind.cant_answer, text="Not in range.", reason_code=reason)
    assert final.model_dump(mode="json")["kind"] == "cant_answer"
