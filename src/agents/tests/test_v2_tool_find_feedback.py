"""find_feedback (P38): the full record (paged, never cut), the diagnosis form, G5 acceptance, the untried list."""

from datetime import UTC, datetime
from typing import Any

import pytest

from earthgrep.agent_schemas import (
    CheckLabel,
    Complaint,
    FinalKind,
    Gate,
    Label,
    LabelSource,
    LoopStep,
    Message,
    SearchType,
    Step,
    StepKind,
    ToolStatus,
    new_id,
)
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import FeedbackDiagnosis, FindFeedbackIn, FindFeedbackOut, SearchIn
from earthgrep_agents.v2.tools import find_feedback as ff
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search

DIAG = {"wants": "Golf courses, not parks", "complaint": "wrong_things", "caused_by": "check",
        "evidence": "r1.3 and r1.7 are parks", "change": "check excluding parks, then refine"}  # fmt: skip


async def _ctx() -> ToolContext:
    ctx = await make_context()
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    rnd = (await ctx.store.list_rounds(s.id))[0]
    first = (await ctx.store.results_for_round(rnd.id))[0]
    await ctx.store.add_labels([
        Label(id=new_id(), search_id=s.id, place_id=first.place_id, label=CheckLabel.sure_no, score=-1.0,
              source=LabelSource.haiku, reason="mown grass, no greens", instead="park", lon=0, lat=0,
              created_at=datetime.now(UTC))
    ])  # fmt: skip
    now = datetime.now(UTC)
    old = Message(id=new_id(), chat_id=ctx.chat_id, role="user", text="golf courses in MA", created_at=now)
    ans = Message(id=new_id(), chat_id=ctx.chat_id, role="agent", text="Found 100.", search_id=s.id,
                  kind=FinalKind.results, created_at=now)  # fmt: skip
    new = Message(id=new_id(), chat_id=ctx.chat_id, role="user", text="half of these are parks", created_at=now)
    for m in (old, ans, new):
        await ctx.store.add_message(m)
    await _step(ctx, "search", {"type": "initial"}, {"round": 1}, summary="s1 round 1 (initial): 100 places")
    ctx.message_id = new_id()  # the follow-up's agent message
    return ctx


async def _step(ctx: ToolContext, name: str, inp: dict[str, Any], out: dict[str, Any], summary: str = "") -> None:
    seq = len(ctx.store.steps) + 1  # type: ignore[attr-defined]
    await ctx.store.add_step(
        Step(id=new_id(), job_id=ctx.job_id, user_id=ctx.user_id, message_id=ctx.message_id, search_id=ctx.search_id,
             seq=seq, kind=StepKind.tool_call, name=name, input=inp, output=out, summary=summary,
             status=ToolStatus.ok, started_at=datetime.now(UTC))
    )  # fmt: skip


def _out(res: ToolResult) -> FindFeedbackOut:
    assert isinstance(res.output, FindFeedbackOut)
    return res.output


async def _diagnose(ctx: ToolContext, **kw: Any) -> ToolResult:
    d = FeedbackDiagnosis.model_validate(DIAG | kw)
    return await ff.FindFeedbackTool().run(ctx, FindFeedbackIn(search_id="s1", diagnosis=d))


async def test_record_has_everything_and_untried() -> None:
    ctx = await _ctx()
    out = _out(await ff.FindFeedbackTool().run(ctx, FindFeedbackIn(search_id="s1")))
    assert out.status is ToolStatus.ok
    assert (out.page, out.pages) == (1, 1)
    rec = out.record
    for part in ("## New message\nhalf of these are parks", "- user: golf courses in MA", "- agent (results)",
                 "Massachusetts (regions: US-MA) · 40 m · 2025", "## Examples (9, 8 accepted)", "- e1 osm way/1000",
                 "- search [ok]: s1 round 1", "sure_no 2, sure_yes 8", "## Round 1 · initial",
                 "(instead: park)", "- r1.100 "):  # fmt: skip
        assert part in rec
    assert "examples from wikidata" in out.untried
    assert "refine (LR)" in out.untried
    assert "check with bias strict" in out.untried
    assert "320 m resolution" in out.untried
    assert not out.diagnosis_accepted


def test_paginate_never_cuts() -> None:
    lines = [f"line {i} " + "x" * (i % 7) for i in range(300)] + ["y" * 500]
    pages = ff.paginate(lines, size=400)
    assert len(pages) > 5
    assert all(len(p) <= 400 for p in pages[:-1])
    assert "\n".join(pages) == "\n".join(lines)  # every line, whole and in order
    assert pages[-1] == "y" * 500
    assert ff.paginate([]) == [""]


async def test_record_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = await _ctx()
    monkeypatch.setattr(ff, "RECORD_PAGE_CHARS", 1000)
    monkeypatch.setattr(ff.paginate, "__defaults__", (1000,))
    first = _out(await ff.FindFeedbackTool().run(ctx, FindFeedbackIn(search_id="s1")))
    assert first.pages > 2
    assert first.next.startswith("Read page 2 of")
    last = _out(await ff.FindFeedbackTool().run(ctx, FindFeedbackIn(search_id="s1", page=99)))
    assert last.page == last.pages
    assert last.next.startswith("Now call")


async def test_diagnosis_needs_the_record_first_then_unlocks_g5() -> None:
    ctx = await _ctx()
    sid = ctx.search_id
    assert sid is not None
    out = _out(await _diagnose(ctx))
    assert out.status is ToolStatus.refused
    assert out.gate is Gate.G5
    assert out.warnings == ["read the record first"]
    assert out.record.startswith("# s1 Golf courses")
    await _step(ctx, "find_feedback", {"search_id": "s1", "diagnosis": DIAG}, out.model_dump(mode="json"))
    res = await _diagnose(ctx)  # the refused call returned the record: it counts as read
    out = _out(res)
    assert out.diagnosis_accepted
    assert out.redo_from is LoopStep.check
    assert "recheck=true" in out.next
    assert res.full is not None
    assert res.full["diagnosis"]["complaint"] == "wrong_things"
    assert not await ff.diagnosis_accepted(ctx.store, ctx.message_id, sid)
    await _step(ctx, "find_feedback", {"diagnosis": DIAG}, res.full)
    assert await ff.diagnosis_accepted(ctx.store, ctx.message_id, sid)


async def test_diagnosis_form_rules() -> None:
    ctx = await _ctx()
    await _step(ctx, "find_feedback", {"search_id": "s1"}, {"record": "..."})
    assert _out(await _diagnose(ctx, caused_by=None)).warnings == ["name the step that caused it (caused_by)"]
    assert _out(await _diagnose(ctx, change=" ")).warnings == ["say what to change"]
    unclear = _out(await _diagnose(ctx, complaint=Complaint.unclear))
    assert unclear.warnings == ["complaint 'unclear' needs a question for the user"]
    res = await _diagnose(ctx, complaint=Complaint.unclear, question="Which parks do you mean?")
    assert res.reply_now
    assert _out(res).redo_from is None
    assert _out(res).next == "Ask the user: Which parks do you mean?"
    show = _out(await _diagnose(ctx, complaint=Complaint.show_differently, caused_by=None, change="filter all"))
    assert show.redo_from is LoopStep.show
    q = _out(await _diagnose(ctx, complaint=Complaint.question_only, caused_by=None, change=""))
    assert q.redo_from is None
    assert q.diagnosis_accepted
    again = _out(await _diagnose(ctx, complaint=Complaint.try_again, caused_by=LoopStep.examples))
    assert again.redo_from is LoopStep.examples
    assert "identical to an earlier one is refused" in again.next


async def test_unknown_search_is_an_error() -> None:
    ctx = await make_context()
    out = _out(await ff.FindFeedbackTool().run(ctx, FindFeedbackIn(search_id="s3")))
    assert out.status is ToolStatus.error
