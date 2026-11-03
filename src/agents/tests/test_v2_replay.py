"""Show results again (v2/replay.py): an old message's round, show and labels sent again as events, with fresh chips."""

from datetime import UTC, datetime, timedelta

import fakeredis

from earthgrep import jobs
from earthgrep.agent_schemas import (
    CheckLabel,
    EventType,
    FinalKind,
    Label,
    LabelSource,
    Message,
    MessageStatus,
    SearchType,
    ShowFilter,
    Step,
    StepKind,
    ToolStatus,
    new_id,
)
from earthgrep_agents.v2.fakes import FakeChipSource, ListSink, make_context
from earthgrep_agents.v2.replay import replay_of, run_replay, snapshot
from earthgrep_agents.v2.schemas import SearchIn, ShowIn
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.show import ShowTool
from earthgrep_agents.v2.tools.testing import seed_search

CYCLE = [CheckLabel.sure_yes, CheckLabel.likely_yes, CheckLabel.unsure, CheckLabel.likely_no, CheckLabel.sure_no]


async def _old_message(filter: ShowFilter = ShowFilter.default, show_step: bool = True):
    """A finished agent message that searched, checked every result and showed the round with `filter`."""
    ctx = await make_context()
    s = await seed_search(ctx)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    now = datetime.now(UTC)
    labels = [
        Label(
            id=new_id(), search_id=s.id, place_id=r.place_id, label=CYCLE[(r.rank - 1) % 5],
            score=CYCLE[(r.rank - 1) % 5].score, source=LabelSource.haiku, reason=f"reason {r.rank}", lon=0, lat=0,
            round_id=rnd.id, chip_id=f"old{r.rank}", created_at=now,
        )
        for r in await ctx.store.results_for_round(rnd.id)
    ]  # fmt: skip
    await ctx.store.add_labels(labels)
    ctx.events = ListSink()
    await ShowTool().run(ctx, ShowIn(search_id="s1", filter=filter))
    if show_step:
        await ctx.store.add_step(
            Step(
                id=new_id(), job_id=ctx.job_id, user_id=ctx.user_id, message_id=ctx.message_id, search_id=s.id, seq=1,
                kind=StepKind.tool_call, name="show", input={"search_id": "s1", "filter": filter.value},
                output={"round": rnd.n}, status=ToolStatus.ok, started_at=now,
            )
        )  # fmt: skip
    agent = Message(
        id=ctx.message_id, chat_id=ctx.chat_id, role="agent", text="Found golf courses.", job_id=ctx.job_id,
        search_id=s.id, status=MessageStatus.done, kind=FinalKind.results, cost_usd=0.12,
        created_at=now - timedelta(seconds=30), finished_at=now + timedelta(milliseconds=1),
    )  # fmt: skip
    await ctx.store.add_message(agent)
    return ctx, s, agent


async def test_snapshot_sends_what_the_message_showed():
    ctx, s, agent = await _old_message(ShowFilter.sure)
    live = ctx.events.of(EventType.show)[-1]
    snap = await snapshot(ctx.store, agent)
    types = [t for t, _ in snap.events]
    assert types == [EventType.searches, EventType.scope, EventType.round, EventType.show, EventType.cost,
                     EventType.final]  # fmt: skip
    show = dict(snap.events)[EventType.show]
    assert show.place_ids == live.place_ids
    assert show.filter is ShowFilter.sure
    final = dict(snap.events)[EventType.final]
    assert (final.kind, final.text, final.search_id, final.cost_usd) == (FinalKind.results, agent.text, s.id, 0.12)
    assert final.elapsed_s is not None
    assert final.elapsed_s >= 30
    assert [lab.place_id for lab, _ in snap.checks] == show.place_ids  # every shown place was checked, best first
    assert all(item.size_m for _, item in snap.checks)


async def test_later_labels_do_not_change_an_old_answer():
    ctx, s, agent = await _old_message()
    before = dict((await snapshot(ctx.store, agent)).events)[EventType.show].place_ids
    later = datetime.now(UTC) + timedelta(hours=1)
    rnd = (await ctx.store.list_rounds(s.id))[-1]
    await ctx.store.add_labels([
        Label(id=new_id(), search_id=s.id, place_id=r.place_id, label=CheckLabel.sure_no, score=-1,
              source=LabelSource.haiku, lon=0, lat=0, created_at=later)
        for r in await ctx.store.results_for_round(rnd.id)
    ])  # fmt: skip
    assert dict((await snapshot(ctx.store, agent)).events)[EventType.show].place_ids == before


async def test_without_a_show_step_the_latest_round_with_the_default_filter():
    ctx, s, agent = await _old_message(ShowFilter.all, show_step=False)
    show = dict((await snapshot(ctx.store, agent)).events)[EventType.show]
    assert show.filter is ShowFilter.default
    assert show.round_id == (await ctx.store.list_rounds(s.id))[-1].id


async def test_replay_job_streams_events_and_fresh_chips():
    ctx, _, _ = await _old_message()
    r = fakeredis.FakeAsyncRedis()
    await jobs.create_job(r, job_id="rp1", session_id="x", conversation_id=str(ctx.chat_id),
                          client_msg_id=str(new_id()), text="", options={"replay_of": ctx.job_id})  # fmt: skip
    assert replay_of(await jobs.get_meta(r, "rp1")) == ctx.job_id
    out = await run_replay(r, "rp1", ctx.job_id, store=ctx.store, chips=FakeChipSource(), settings=ctx.settings)
    assert out.startswith("replayed")
    job = await jobs.get_job(r, "rp1")
    assert job["status"] == "done"
    types = [e["type"] for e in job["events"]]
    assert types[:2] == ["status", "status"]
    assert types[-1] == "status"
    assert types.index("final") < types.index("check_result")  # the answer and the list come before the images
    checks = [e["data"] for e in job["events"] if e["type"] == "check_result"]
    shown = next(e["data"] for e in job["events"] if e["type"] == "show")["place_ids"]
    assert sorted(c["place_id"] for c in checks) == sorted(shown)
    assert all(c["chip_url"] == f"/api/v1/chips/{c['chip_id']}" for c in checks)
    assert all(not c["chip_id"].startswith("old") for c in checks)  # fetched again, not the expired ids
    assert await jobs.get_chip(r, checks[0]["chip_id"]) is not None  # served by GET /api/v1/chips/{id}
    assert (await ctx.store.message_for_job(ctx.job_id)).status is MessageStatus.done  # the chat is untouched


async def test_replay_of_an_unknown_job_fails_cleanly():
    ctx = await make_context()
    r = fakeredis.FakeAsyncRedis()
    await jobs.create_job(r, job_id="rp2", session_id="x", conversation_id=str(ctx.chat_id),
                          client_msg_id=str(new_id()), text="")  # fmt: skip
    assert (await run_replay(r, "rp2", "nope", store=ctx.store, chips=None, settings=ctx.settings)).startswith("failed")
    assert (await jobs.get_meta(r, "rp2"))["status"] == "failed"
