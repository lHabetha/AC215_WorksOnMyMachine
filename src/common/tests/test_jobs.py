import asyncio

import fakeredis

from earthgrep import jobs


async def test_create_append_read():
    r = fakeredis.FakeAsyncRedis()
    meta = await jobs.create_job(
        r, job_id="j1", session_id="s1", conversation_id="c", client_msg_id="m", text="golf", options={"k": 5}
    )
    assert meta["status"] == "queued"
    assert await jobs.append_event(r, "j1", "plan", {"concept": "golf_course", "regions": ["US-MA"]}) == 2
    job = await jobs.get_job(r, "j1")
    assert job["last_seq"] == 2
    assert job["options"] == {"k": 5}
    assert job["session_id"] == "s1"
    assert [e["seq"] for e in job["events"]] == [1, 2]
    assert job["events"][1] == {
        "seq": 2,
        "type": "plan",
        "at": job["events"][1]["at"],
        "data": job["events"][1]["data"],
    }
    assert [e["seq"] for e in (await jobs.get_job(r, "j1", after=1))["events"]] == [2]
    assert await r.ttl(jobs.job_key("j1")) > 23 * 3600
    assert await r.ttl(jobs.events_key("j1")) > 23 * 3600


async def test_concurrent_appends_keep_seq_order():
    r = fakeredis.FakeAsyncRedis()
    await jobs.create_job(r, job_id="j", session_id="s", conversation_id="c", client_msg_id="m", text="t")
    seqs = await asyncio.gather(*(jobs.append_event(r, "j", "check", {"i": i}) for i in range(50)))
    assert sorted(seqs) == list(range(2, 52))
    events = await jobs.get_events(r, "j")
    assert [e["seq"] for e in events] == list(range(1, 52))


async def test_expired_job_is_not_resurrected():
    r = fakeredis.FakeAsyncRedis()
    assert await jobs.append_event(r, "gone", "status", {"phase": "running"}) == 0
    assert await jobs.get_job(r, "gone") is None
    assert not await r.exists(jobs.events_key("gone"))


async def test_status_and_chips():
    r = fakeredis.FakeAsyncRedis()
    await jobs.create_job(r, job_id="j", session_id="s", conversation_id="c", client_msg_id="m", text="t")
    await jobs.set_status(r, "j", "running")
    assert (await jobs.get_meta(r, "j"))["status"] == "running"
    await jobs.set_status(r, "missing", "running")
    assert not await r.exists(jobs.job_key("missing"))
    await jobs.store_chip(r, "c1", b"png")
    assert await jobs.get_chip(r, "c1") == b"png"
    assert await jobs.get_chip(r, "c2") is None


async def test_request_cancel_only_for_open_jobs():
    r = fakeredis.FakeAsyncRedis()
    await jobs.create_job(r, job_id="j", session_id="s", conversation_id="c", client_msg_id="m", text="t")
    before = (await jobs.get_meta(r, "j"))["updated_at"]
    assert not await jobs.cancel_requested(r, "j")
    assert await jobs.request_cancel(r, "j")
    first = (await jobs.get_meta(r, "j"))["cancel_requested"]
    assert await jobs.request_cancel(r, "j")  # asking twice is fine; the first time is kept
    meta = await jobs.get_meta(r, "j")
    assert (meta["cancel_requested"], meta["updated_at"]) == (first, before)  # the sweeper's clock is untouched
    assert await jobs.cancel_requested(r, "j")
    assert not await jobs.request_cancel(r, "missing")
    assert not await jobs.cancel_requested(r, "missing")
    await jobs.create_job(r, job_id="d", session_id="s", conversation_id="c", client_msg_id="m2", text="t")
    for status in ("done", "failed", "cancelled"):
        await jobs.set_status(r, "d", status)
        assert not await jobs.request_cancel(r, "d")
    assert not await jobs.cancel_requested(r, "d")
