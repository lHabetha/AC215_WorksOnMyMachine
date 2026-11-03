"""The ChatStore suite: every implementation in conftest.STORE_FACTORIES must pass it (memory now, Postgres in P11)."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from earthgrep import agent_schemas as a
from earthgrep.chats import StoreError, latest_labels, utcnow


def now() -> datetime:
    return utcnow()


def place(search_id: UUID, origin: str = "result", lon: float = -71.0) -> a.Place:
    return a.Place(
        id=a.new_id(), search_id=search_id, origin=a.PlaceOrigin(origin), source="search", lon=lon, lat=42.0,
        created_at=now(),
    )  # fmt: skip


def label(search_id: UUID, place_id: UUID, lab: str = "sure_yes", source: str = "haiku") -> a.Label:
    cl = a.CheckLabel(lab)
    return a.Label(
        id=a.new_id(), search_id=search_id, place_id=place_id, label=cl, score=cl.score,
        source=a.LabelSource(source), lon=-71.0, lat=42.0, created_at=now(),
    )  # fmt: skip


def scope(search_id: UUID) -> a.Scope:
    return a.Scope(
        id=a.new_id(), search_id=search_id, kind="regions", label="Massachusetts", regions=["US-MA"],
        resolution_m=a.Resolution.m40, cells=13_000_000, coverage=1.0, search_possible=True, created_at=now(),
    )  # fmt: skip


async def chat_with_search(store: Any, user: str = "u1") -> tuple[a.Chat, a.Search]:
    chat = await store.create_chat(user, title="Golf")
    return chat, await store.open_search(chat.id, "Golf courses")


async def test_chats_are_per_user_and_soft_deleted(store: Any) -> None:
    c1 = await store.create_chat("u1", title="one")
    await store.create_chat("u1", title="two")
    await store.create_chat("u2", title="theirs")
    assert [c.title for c in await store.list_chats("u1")] == ["two", "one"]
    assert await store.get_chat(c1.id, "u2") is None  # another user's chat reads as missing
    assert await store.rename_chat(c1.id, "u2", "x") is None
    assert (await store.rename_chat(c1.id, "u1", "renamed")).title == "renamed"
    assert await store.delete_chat(c1.id, "u2") is False
    assert await store.delete_chat(c1.id, "u1") is True
    assert await store.get_chat(c1.id, "u1") is None
    assert [c.title for c in await store.list_chats("u1")] == ["two"]
    with pytest.raises(StoreError):
        await store.create_chat("u2", chat_id=c1.id)  # a chat id never moves to another user


async def test_open_search_gives_handles_and_activates(store: Any) -> None:
    chat, s1 = await chat_with_search(store)
    s2 = await store.open_search(chat.id, "Driving ranges")
    assert (s1.handle, s2.handle) == ("s1", "s2")
    assert (await store.get_chat(chat.id, "u1")).active_search_id == s2.id
    await store.set_active_search(chat.id, s1.id)
    assert (await store.get_chat(chat.id, "u1")).active_search_id == s1.id
    assert [s.handle for s in await store.list_searches(chat.id)] == ["s1", "s2"]
    s1 = await store.update_search(s1.id, rounds=2, shown=94, resolution_m=a.Resolution.m40)
    assert a.search_line(s1, "MA") == "s1 Golf courses in MA · round 2 · 94 shown · 40 m · 2025"


async def test_messages_and_job_lookup(store: Any) -> None:
    chat, s = await chat_with_search(store)
    t = now()
    await store.add_message(
        a.Message(id=a.new_id(), chat_id=chat.id, role="user", text="golf", job_id="j1", created_at=t)
    )
    agent = a.Message(
        id=a.new_id(), chat_id=chat.id, role="agent", job_id="j1", status=a.MessageStatus.running, created_at=t
    )
    await store.add_message(agent)
    done = await store.update_message(agent.id, status=a.MessageStatus.done, kind=a.FinalKind.results, search_id=s.id)
    assert done.kind is a.FinalKind.results
    assert (await store.message_for_job("j1")).id == agent.id
    assert [m.role for m in await store.list_messages(chat.id)] == ["user", "agent"]


async def test_rounds_results_and_places(store: Any) -> None:
    _, s = await chat_with_search(store)
    sc = await store.add_scope(scope(s.id))
    assert (await store.get_scope(sc.id)).regions == ["US-MA"]
    ps = [place(s.id, lon=-71 + i / 100) for i in range(3)]
    await store.add_places(ps)
    rnd = a.Round(
        id=a.new_id(), search_id=s.id, n=1, type=a.SearchType.initial, scope_id=sc.id,
        resolution_m=a.Resolution.m40, potential_results=100, direction=[0.125] * 64, fingerprint="f1",
        created_at=now(),
    )  # fmt: skip
    results = [a.Result(round_id=rnd.id, place_id=p.id, rank=i + 1, score=0.9 - i / 10) for i, p in enumerate(ps)]
    await store.add_round(rnd, results)
    assert [r.rank for r in await store.results_for_round(rnd.id)] == [1, 2, 3]
    with pytest.raises(StoreError):
        await store.add_round(rnd.model_copy(update={"id": a.new_id()}), [])  # round n=1 exists
    await store.update_round(rnd.id, diagnosis=a.Diagnosis.ranking)
    assert (await store.list_rounds(s.id))[0].diagnosis is a.Diagnosis.ranking
    assert len(await store.get_places(s.id, [ps[0].id])) == 1
    assert (await store.update_place(ps[0].id, accepted=True)).accepted is True


async def test_labels_never_cross_searches(store: Any) -> None:
    """No label sharing (02-build-plan): a search reads only its own labels, and a label cannot point at another
    search's place."""
    chat, s1 = await chat_with_search(store)
    s2 = await store.open_search(chat.id, "Driving ranges")
    p1, p2 = place(s1.id), place(s2.id)
    await store.add_places([p1, p2])
    await store.add_labels([label(s1.id, p1.id, "sure_yes")])
    await store.add_labels([label(s2.id, p2.id, "sure_no")])
    with pytest.raises(StoreError):
        await store.add_labels([label(s2.id, p1.id)])  # s2 labelling s1's place
    l1, l2 = await store.labels_for_search(s1.id), await store.labels_for_search(s2.id)
    assert [(x.search_id, x.label) for x in l1] == [(s1.id, a.CheckLabel.sure_yes)]
    assert [(x.search_id, x.label) for x in l2] == [(s2.id, a.CheckLabel.sure_no)]
    other_chat, s3 = await chat_with_search(store, "u2")
    assert await store.labels_for_search(s3.id) == []
    assert other_chat.id != chat.id


async def test_latest_label_user_wins(store: Any) -> None:
    _, s = await chat_with_search(store)
    p = place(s.id)
    await store.add_places([p])
    await store.add_labels([label(s.id, p.id, "likely_no", "user"), label(s.id, p.id, "sure_yes", "haiku")])
    assert latest_labels(await store.labels_for_search(s.id))[p.id].label is a.CheckLabel.likely_no


async def test_agent_label_beats_haiku_not_the_user(store: Any) -> None:
    """The agent's own label after it looked (tool look, migration 0008) counts over a newer Haiku label."""
    _, s = await chat_with_search(store)
    p, q = place(s.id), place(s.id)
    await store.add_places([p, q])
    await store.add_labels([label(s.id, p.id, "sure_yes", "agent"), label(s.id, p.id, "likely_no", "haiku")])
    await store.add_labels([label(s.id, q.id, "sure_yes", "agent"), label(s.id, q.id, "sure_no", "user")])
    latest = latest_labels(await store.labels_for_search(s.id))
    assert (latest[p.id].label, latest[p.id].source) == (a.CheckLabel.sure_yes, a.LabelSource.agent)
    assert latest[q.id].label is a.CheckLabel.sure_no


async def test_steps(store: Any) -> None:
    chat, s = await chat_with_search(store)
    msg = a.new_id()
    st = a.Step(
        id=a.new_id(), job_id="j1", user_id="u1", chat_id=chat.id, message_id=msg, search_id=s.id, seq=1,
        kind=a.StepKind.tool_call, name="set_scope", input={"search_id": "new"},
        started_at=datetime(2026, 10, 29, tzinfo=UTC),
    )  # fmt: skip
    await store.add_step(st)
    with pytest.raises(StoreError):
        await store.add_step(st.model_copy(update={"id": a.new_id()}))  # (job_id, seq) is unique
    await store.update_step(st.id, output={"status": "ok"}, status=a.ToolStatus.ok, ms=12)
    assert (await store.get_step(st.id)).output == {"status": "ok"}
    assert [x.id for x in await store.steps_for_search(s.id)] == [st.id]
    assert [x.id for x in await store.steps_for_message(msg)] == [st.id]


async def test_usage_totals_rows_and_deleted_chats(store: Any) -> None:
    async def turn(user: str, chat: Any, text: str, usd: float, days_ago: int) -> None:
        job = a.new_id().hex
        at = now() - timedelta(days=days_ago)
        await store.add_message(
            a.Message(id=a.new_id(), chat_id=chat.id, role="user", text=text, job_id=job, created_at=at)
        )
        msg = a.Message(id=a.new_id(), chat_id=chat.id, role="agent", job_id=job, cost_usd=usd, created_at=at)
        await store.add_message(msg)
        if not hasattr(store, "pool"):
            return
        for part in (usd / 2, usd / 2):  # the ledger has one row per Anthropic response
            await store.pool.execute(
                "INSERT INTO llm_calls (anthropic_id, job_id, user_id, purpose, model, price_version, usd, created_at) "
                "VALUES ($1, $2, $3, 'agent', 'm', 'p', $4, $5)",
                a.new_id().hex, job, user, part, at,
            )  # fmt: skip

    user = a.new_id().hex
    kept, gone = await store.create_chat(user, title="k"), await store.create_chat(user, title="g")
    await turn(user, kept, "old golf", 0.5, 30)
    await turn(user, gone, "secret", 0.25, 3)
    await turn(user, kept, "new golf", 0.1, 1)
    other = await store.create_chat("someone else", title="o")
    await turn("someone else", other, "theirs", 9.0, 1)
    await store.delete_chat(gone.id, user)

    u = await store.usage(user)
    assert u.total_usd == pytest.approx(0.85)
    assert u.last_7_days_usd == pytest.approx(0.35)
    assert [r.text for r in u.rows] == ["new golf", None, "old golf"]
    assert u.rows[0].usd == pytest.approx(0.1)
    page = await store.usage(user, limit=1, before=u.rows[0].at)
    assert [r.text for r in page.rows] == [None]
    assert page.total_usd == pytest.approx(0.85)
    assert (await store.usage("nobody")).rows == []


def chat_file(chat: a.Chat, message_id: UUID, content: bytes, fmt: str = "pdf") -> a.ChatFile:
    f = a.FileFormat(fmt)
    return a.ChatFile(
        id=a.new_id(), chat_id=chat.id, message_id=message_id, job_id="j1", user_id=chat.user_id, format=f,
        name=f"golf-courses.{fmt}", media_type=a.FILE_MEDIA_TYPES[f], size=len(content), round=1, places=3,
        created_at=now(),
    )  # fmt: skip


async def test_files_are_the_owners_only(store: Any) -> None:
    chat, search = await chat_with_search(store)
    msg = a.new_id()
    pdf = chat_file(chat, msg, b"%PDF-1.7 ...").model_copy(update={"search_id": search.id})
    csv = chat_file(chat, msg, b"a,b\n", "csv")
    assert (await store.add_file(pdf, b"%PDF-1.7 ...")).id == pdf.id
    await store.add_file(csv, b"a,b\n")
    got = await store.get_file(pdf.id, "u1")
    assert got is not None
    assert got == (pdf, b"%PDF-1.7 ...")
    assert [f.format for f in await store.files_for_message(msg)] == ["pdf", "csv"]
    assert await store.files_for_message(a.new_id()) == []
    assert await store.get_file(pdf.id, "u2") is None  # another user's file reads as missing
    assert await store.get_file(a.new_id(), "u1") is None
    with pytest.raises(StoreError):
        await store.add_file(chat_file(chat, msg, b"x"), b"xy")  # size must match the bytes
    with pytest.raises(StoreError):
        await store.add_file(chat_file(chat.model_copy(update={"id": a.new_id()}), msg, b"x"), b"x")  # unknown chat
    await store.delete_chat(chat.id, "u1")
    assert await store.get_file(pdf.id, "u1") is None  # a deleted chat's files are gone with it
