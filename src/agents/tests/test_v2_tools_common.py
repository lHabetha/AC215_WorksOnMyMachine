"""v2 tool helpers: loading a search by handle, refusals with the tool's own model, refs, scope and changed lines."""

from datetime import UTC, datetime

import pytest

from earthgrep.agent_schemas import CheckBias, Gate, Resolution, Round, SearchType, ToolStatus, new_id
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import ShowOut
from earthgrep_agents.v2.tools.common import (
    ToolFail,
    changed_line,
    example_refs,
    fail_result,
    load_search,
    result_ref,
    scope_line,
)
from earthgrep_agents.v2.tools.testing import seed_search


async def test_load_search_by_handle_and_store_fallback() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    got = await load_search(ctx, "s1")
    assert got.search.id == s.id
    assert got.scope is not None
    ctx.handles.clear()  # not filled by the loop: read from the store
    assert (await load_search(ctx, "s1")).search.id == s.id
    with pytest.raises(ToolFail) as e:
        await load_search(ctx, "s9")
    assert e.value.status is ToolStatus.error


async def test_load_search_refuses_without_scope_or_when_not_possible() -> None:
    ctx = await make_context()
    await ctx.store.open_search(ctx.chat_id, "bare")
    with pytest.raises(ToolFail) as e:
        await load_search(ctx, "s1")
    assert e.value.gate is Gate.G1
    assert (await load_search(ctx, "s1", need_scope=False)).scope is None
    await seed_search(ctx, possible=False)
    with pytest.raises(ToolFail) as e:
        await load_search(ctx, "s2")
    assert e.value.gate is Gate.G1
    assert "not possible" in e.value.message


async def test_fail_result_uses_the_tools_model() -> None:
    ctx = await make_context()
    res = await fail_result(
        ctx, ShowOut, ToolFail(ToolStatus.refused, "no round", "Search first.", Gate.G1), search_id="s1"
    )
    out = res.output
    assert isinstance(out, ShowOut)
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G1
    assert out.warnings == ["no round"]
    assert out.budget.usd_left == 2.0
    assert res.summary.startswith("refused")


async def test_refs_and_scope_line() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, examples=3, rejected=1)
    refs = example_refs(await ctx.store.get_places(s.id))
    assert sorted(refs.values()) == ["e1", "e2", "e3", "e4"]
    assert result_ref(2, 15) == "r2.15"
    scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    assert scope is not None
    assert scope_line(scope) == "Massachusetts · 2025 · 40 m"


def _round(n: int, **kw: object) -> Round:
    base = {
        "id": new_id(), "search_id": new_id(), "n": n, "type": SearchType.initial, "scope_id": SCOPE,
        "resolution_m": Resolution.m40, "potential_results": 100, "direction": [0.1] * 64, "fingerprint": "f",
        "example_ids": EX, "created_at": datetime.now(UTC),
    }  # fmt: skip
    return Round.model_validate(base | kw)


SCOPE = new_id()
EX = [new_id() for _ in range(3)]


def test_changed_line() -> None:
    r1 = _round(1)
    assert changed_line(None, r1) is None
    assert changed_line(r1, _round(2)) == "Changed since round 1: nothing"
    r2 = _round(2, type=SearchType.refine, label_count=64, direction=[0.1] * 65)
    assert changed_line(r1, r2) == "Changed since round 1: LR on 64 labels (was initial)"
    r3 = _round(
        3, example_ids=[*EX[1:], new_id(), new_id()], check_bias=CheckBias.strict, scope_id=new_id(),
        resolution_m=Resolution.m320, potential_results=500,
    )  # fmt: skip
    line = changed_line(r1, r3, {"wikidata"})
    assert line == (
        "Changed since round 1: 2 new examples (wikidata); 1 example dropped; check bias strict; new scope; "
        "320 m instead of 40 m; 500 potential results instead of 100"
    )
    assert changed_line(r2, _round(4)) == "Changed since round 2: initial search instead of refine"
