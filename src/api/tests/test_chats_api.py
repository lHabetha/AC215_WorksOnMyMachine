"""v2 chats in the API (P12, P13): POST /jobs writes the chat turn, /chats, cancel, steps, job history after Redis."""

import uuid
import warnings
from datetime import UTC, datetime, timedelta

from earthgrep import agent_schemas as a
from earthgrep import jobs as store

from . import test_app
from .test_app import H, assert_error, login, new_job

env = test_app.env  # the API test client fixture

V1 = "/api/v1"


def chats(client):
    return client.app.state.v1.state.chats


def call(client, fn, *args, **kw):
    return client.portal.call(lambda: fn(*args, **kw))


def add_bob(client, accounts):
    pw = accounts.users["u-ada"].password_hash
    call(client, accounts.create_user, email="bob@example.com", name="Bob", password_hash=pw, role="member")


def job_in(client, chat_id, text="golf courses in Massachusetts", **options):
    body = {"text": text, "conversation_id": str(chat_id), "client_msg_id": str(uuid.uuid4())}
    if options:
        body["options"] = options
    return client.post(f"{V1}/jobs", json=body, headers=H)


def test_post_job_writes_chat_and_both_messages(env):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    r = job_in(client, chat_id, text="  golf   courses in Massachusetts and all of the rest of New England, please  ")
    assert r.status_code == 202
    job = r.json()
    msgs = call(client, chats(client).list_messages, chat_id)
    assert [m.role for m in msgs] == ["user", "agent"]
    user, agent = msgs
    assert str(user.id) == job["client_msg_id"]
    assert (user.job_id, agent.job_id, agent.status) == (job["job_id"], job["job_id"], a.MessageStatus.queued)
    c = client.get(f"{V1}/chats").json()["chats"]
    assert [x["id"] for x in c] == [str(chat_id)]
    assert c[0]["title"].startswith("golf courses in Massachusetts and all")
    assert c[0]["title"].endswith("…")
    assert len(c[0]["title"]) == 60
    assert job_in(client, chat_id, text="and in Maine").status_code == 202  # same chat, same title
    assert len(call(client, chats(client).list_messages, chat_id)) == 4
    assert client.get(f"{V1}/chats/{chat_id}").json()["chat"]["title"] == c[0]["title"]


def test_other_users_chats_are_404(env, accounts):
    client, state, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id).json()["job_id"]
    client.cookies.clear()
    add_bob(client, accounts)
    login(client, email="bob@example.com")
    assert client.get(f"{V1}/chats").json() == {"chats": [], "next_before": None}
    assert_error(client.get(f"{V1}/chats/{chat_id}"), 404, "not_found")
    assert_error(client.patch(f"{V1}/chats/{chat_id}", json={"title": "mine"}, headers=H), 404, "not_found")
    assert_error(client.delete(f"{V1}/chats/{chat_id}", headers=H), 404, "not_found")
    assert_error(client.post(f"{V1}/jobs/{job_id}/cancel", headers=H), 404, "not_found")
    assert_error(job_in(client, chat_id), 404, "not_found")  # cannot post into Ada's chat
    assert len(state["enqueued"]) == 1
    assert job_in(client, uuid.uuid4()).status_code == 202  # the rate limit was given back


def test_list_rename_delete(env):
    client, _, _ = env
    login(client)
    ids = [uuid.uuid4() for _ in range(3)]
    for cid in ids:
        assert job_in(client, cid).status_code == 202
    page = client.get(f"{V1}/chats?limit=2").json()
    assert [c["id"] for c in page["chats"]] == [str(ids[2]), str(ids[1])]
    rest = client.get(f"{V1}/chats", params={"before": page["next_before"]}).json()
    assert [c["id"] for c in rest["chats"]] == [str(ids[0])]
    assert rest["next_before"] is None
    r = client.patch(f"{V1}/chats/{ids[0]}", json={"title": "  Golf  "}, headers=H)
    assert r.json()["title"] == "Golf"
    assert_error(client.patch(f"{V1}/chats/{ids[0]}", json={"title": ""}, headers=H), 422, "validation_error")
    assert client.delete(f"{V1}/chats/{ids[0]}", headers=H).status_code == 204
    assert_error(client.get(f"{V1}/chats/{ids[0]}"), 404, "not_found")
    call(client, client.app.state.redis.delete, "rl:jobs:u:u-ada")  # the fixture allows 3 jobs an hour
    assert_error(job_in(client, ids[0]), 404, "not_found")  # a deleted chat takes no new messages
    assert str(ids[0]) not in {c["id"] for c in client.get(f"{V1}/chats").json()["chats"]}


def test_delete_cancels_the_running_job(env):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id).json()["job_id"]
    r = client.app.state.redis
    assert not call(client, store.cancel_requested, r, job_id)
    assert client.delete(f"{V1}/chats/{chat_id}", headers=H).status_code == 204
    assert call(client, store.cancel_requested, r, job_id)


def test_search_id_must_be_in_the_chat(env):
    client, _, _ = env
    login(client)
    chat_id, other = uuid.uuid4(), uuid.uuid4()
    job_in(client, chat_id)
    job_in(client, other)
    s = call(client, chats(client).open_search, other, "Golf")
    assert_error(job_in(client, chat_id, search_id=str(s.id)), 404, "not_found")
    assert_error(job_in(client, chat_id, search_id=str(uuid.uuid4())), 404, "not_found")
    assert job_in(client, other, search_id=str(s.id)).status_code == 202
    user = call(client, chats(client).list_messages, other)[-2]
    assert user.search_id == s.id


def now():
    return datetime.now(UTC)


def seed_search(client, chat_id, job_id):
    """A search with a scope, one round of 3 places, labels (one sure_no) and a `show` step."""
    st = chats(client)
    s = call(client, st.open_search, chat_id, "Golf courses")
    sc = a.Scope(
        id=a.new_id(), search_id=s.id, kind="regions", label="Massachusetts", regions=["US-MA"],
        resolution_m=a.Resolution.m40, cells=13_000_000, coverage=1.0, search_possible=True, created_at=now(),
    )  # fmt: skip
    call(client, st.add_scope, sc)
    call(client, st.update_search, s.id, scope_id=sc.id)
    ps = [
        a.Place(id=a.new_id(), search_id=s.id, origin=o, source="search", lon=-71, lat=42, created_at=now())
        for o in ("example", "result", "result", "result")
    ]
    call(client, st.add_places, ps)
    rnd = a.Round(
        id=a.new_id(), search_id=s.id, n=1, type=a.SearchType.initial, scope_id=sc.id, resolution_m=a.Resolution.m40,
        potential_results=100, direction=[0.125] * 64, fingerprint="f", created_at=now(),
    )  # fmt: skip
    results = [a.Result(round_id=rnd.id, place_id=p.id, rank=i + 1, score=0.9) for i, p in enumerate(ps[1:])]
    call(client, st.add_round, rnd, results)
    labels = [
        a.Label(
            id=a.new_id(),
            search_id=s.id,
            place_id=p.id,
            label=a.CheckLabel(lab),
            score=a.CHECK_SCORES[lab],
            source=a.LabelSource.haiku,
            lon=-71,
            lat=42,
            created_at=now(),
        )
        for p, lab in zip(ps[1:3], ("sure_yes", "sure_no"), strict=True)
    ]
    call(client, st.add_labels, labels)
    step = a.Step(
        id=a.new_id(), job_id=job_id, user_id="u-ada", chat_id=chat_id, search_id=s.id, seq=1,
        kind=a.StepKind.tool_call, name="show", input={"search_id": "s1"}, output={"status": "ok", "shown": 2},
        status=a.ToolStatus.ok, started_at=now(),
    )  # fmt: skip
    call(client, st.add_step, step)
    return s, ps, step


def test_chat_detail_and_steps(env, accounts):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id).json()["job_id"]
    s, ps, step = seed_search(client, chat_id, job_id)
    d = client.get(f"{V1}/chats/{chat_id}").json()
    assert d["chat"]["active_search_id"] == str(s.id)
    assert [m["role"] for m in d["messages"]] == ["user", "agent"]
    (sd,) = d["searches"]
    assert sd["scope"]["label"] == "Massachusetts"
    assert sd["latest_round"]["n"] == 1
    assert [r["rank"] for r in sd["results"]] == [1, 2, 3]
    assert {p["id"] for p in sd["places"]} == {str(p.id) for p in ps}
    assert len(sd["labels"]) == 2
    shown = sd["shown"]
    assert shown["filter"] == "default"
    assert shown["place_ids"] == [str(ps[1].id), str(ps[3].id)]  # sure_no hidden, unchecked kept
    assert (shown["total"], shown["scope_line"]) == (3, "Massachusetts · 2025 · 40 m")
    got = client.get(f"{V1}/steps/{step.id}").json()["step"]
    assert got["output"] == {"status": "ok", "shown": 2}
    assert_error(client.get(f"{V1}/steps/{uuid.uuid4()}"), 404, "not_found")
    client.cookies.clear()
    add_bob(client, accounts)
    login(client, email="bob@example.com")
    assert_error(client.get(f"{V1}/steps/{step.id}"), 404, "not_found")


def test_chat_detail_shows_the_unsure_examples_like_show(env):
    """A reopened chat's `shown` has the search's unsure examples after the round's places, as `show` sent them."""
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id).json()["job_id"]
    _, ps, _ = seed_search(client, chat_id, job_id)  # ps[0] is the example
    unsure = a.Label(id=a.new_id(), search_id=ps[0].search_id, place_id=ps[0].id, label=a.CheckLabel.unsure, lon=-71,
                     lat=42, score=0.0, source=a.LabelSource.haiku, created_at=now())  # fmt: skip
    call(client, chats(client).add_labels, [unsure])
    (sd,) = client.get(f"{V1}/chats/{chat_id}").json()["searches"]
    assert sd["shown"]["place_ids"] == [str(ps[1].id), str(ps[3].id), str(ps[0].id)]
    assert sd["shown"]["note"] == "1 unsure examples shown too"
    assert str(ps[0].id) in {p["id"] for p in sd["places"]}  # the app can draw it


def test_cancel(env):
    client, _, _ = env
    login(client)
    job_id = new_job(client).json()["job_id"]
    r = client.post(f"{V1}/jobs/{job_id}/cancel", headers=H)
    assert (r.status_code, r.json()) == (202, {"job_id": job_id, "status": "cancelled"})
    assert call(client, store.cancel_requested, client.app.state.redis, job_id)
    call(client, store.set_status, client.app.state.redis, job_id, "done")
    assert client.post(f"{V1}/jobs/{job_id}/cancel", headers=H).json()["status"] == "done"  # it ended first
    assert_error(client.post(f"{V1}/jobs/nope/cancel", headers=H), 404, "not_found")


def test_cancel_a_job_whose_worker_is_gone(env):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id, text="wind farms").json()["job_id"]
    r = client.app.state.redis
    call(client, store.set_status, r, job_id, "running")
    call(client, store.claim_job, r, job_id, "dead-container")  # its worker restarted: no heartbeat key
    res = client.post(f"{V1}/jobs/{job_id}/cancel", headers=H)
    assert (res.status_code, res.json()["status"]) == (202, "cancelled")
    meta = call(client, store.get_job, r, job_id)
    assert meta["status"] == "cancelled"
    assert meta["events"][-1]["data"] == {"phase": "cancelled", "detail": "worker stopped"}
    agent = call(client, chats(client).message_for_job, job_id)
    assert (agent.status, agent.kind) == (a.MessageStatus.cancelled, a.FinalKind.cancelled)
    # a job whose worker is alive only gets the flag; the worker ends it after its current step
    live = job_in(client, chat_id, text="again").json()["job_id"]
    call(client, store.set_status, r, live, "running")
    call(client, store.claim_job, r, live, "live-container")
    call(client, store.worker_heartbeat, r, "live-container")
    assert client.post(f"{V1}/jobs/{live}/cancel", headers=H).json()["status"] == "cancelled"
    assert call(client, store.get_meta, r, live)["status"] == "running"
    assert call(client, store.cancel_requested, r, live)


def test_job_history_after_redis_forgot_it(env):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job = job_in(client, chat_id, text="golf in Ohio").json()
    job_id = job["job_id"]
    agent = call(client, chats(client).message_for_job, job_id)
    done = dict(status=a.MessageStatus.done, kind=a.FinalKind.results, text="Found 40.", cost_usd=0.42,
                finished_at=now())  # fmt: skip
    call(client, chats(client).update_message, agent.id, **done)
    call(client, store.set_status, client.app.state.redis, job_id, "done")
    assert client.get(f"{V1}/jobs/{job_id}").json()["cost_usd"] == 0.42  # finished: cost from the message
    call(client, client.app.state.redis.flushall)  # 24 h later
    g = client.get(f"{V1}/jobs/{job_id}").json()
    assert (g["status"], g["text"], g["cost_usd"]) == ("done", "golf in Ohio", 0.42)
    assert (g["conversation_id"], g["client_msg_id"]) == (str(chat_id), job["client_msg_id"])
    assert [e["type"] for e in g["events"]] == ["status", "final"]
    assert g["events"][0]["data"]["detail"] == "history"  # the app offers "Show results again"
    assert g["events"][1]["data"]["text"] == "Found 40."
    assert client.get(f"{V1}/jobs/{job_id}?after=1").json()["events"][0]["type"] == "final"
    assert client.post(f"{V1}/jobs/{job_id}/cancel", headers=H).json()["status"] == "done"


def test_job_history_keeps_the_scope_outline(env):
    client, _, _ = env
    login(client)
    job_id = job_in(client, uuid.uuid4(), text="golf in Texas").json()["job_id"]
    st = chats(client)
    agent = call(client, st.message_for_job, job_id)
    s = call(client, st.open_search, agent.chat_id, "Golf")
    outline = {"type": "Polygon", "coordinates": [[[-106, 26], [-94, 26], [-94, 36], [-106, 26]]]}
    scope = a.Scope(
        id=a.new_id(), search_id=s.id, kind="regions", label="Texas", regions=["US-TX"], polygon=outline,
        resolution_m=a.Resolution.m40, cells=430, coverage=1.0, search_possible=True, created_at=now(),
    )  # fmt: skip
    call(client, st.add_scope, scope)
    call(client, st.update_search, s.id, scope_id=scope.id)
    call(client, st.update_message, agent.id, status=a.MessageStatus.done, kind=a.FinalKind.results, text="Done.",
         search_id=s.id, finished_at=now())  # fmt: skip
    call(client, store.set_status, client.app.state.redis, job_id, "done")
    call(client, client.app.state.redis.flushall)
    g = client.get(f"{V1}/jobs/{job_id}").json()
    assert [e["type"] for e in g["events"]] == ["status", "scope", "final"]
    assert [e["seq"] for e in g["events"]] == [1, 2, 3]
    assert g["events"][1]["data"]["scope"]["polygon"] == outline


def test_replay_queues_one_job_per_old_job_for_its_owner(env, accounts):
    client, state, _ = env
    login(client)
    job_id = job_in(client, uuid.uuid4(), text="golf in Utah").json()["job_id"]
    call(client, client.app.state.redis.flushall)  # 24 h later
    r = client.post(f"{V1}/jobs/{job_id}/replay", headers=H)
    assert r.status_code == 202
    rp = r.json()
    assert rp["job_id"] != job_id
    assert rp["status"] == "queued"
    assert state["enqueued"][-1] == rp["job_id"]
    meta = call(client, store.get_meta, client.app.state.redis, rp["job_id"])
    assert meta["options"] == {"replay_of": job_id}
    assert client.get(f"{V1}/jobs/{rp['job_id']}").json()["status"] == "queued"  # polled like any job
    assert client.post(f"{V1}/jobs/{job_id}/replay", headers=H).json()["job_id"] == rp["job_id"]  # no second one
    assert len(state["enqueued"]) == 2
    assert_error(client.post(f"{V1}/jobs/nope/replay", headers=H), 404, "not_found")
    client.cookies.clear()
    add_bob(client, accounts)
    login(client, email="bob@example.com")
    assert_error(client.post(f"{V1}/jobs/{job_id}/replay", headers=H), 404, "not_found")


def test_usage_needs_login_and_gives_one_line_per_query(env):
    client, _, _ = env
    assert client.get(f"{V1}/usage").status_code == 401
    login(client)
    assert client.get(f"{V1}/usage").json() == {
        "total_usd": 0.0, "last_7_days_usd": 0.0, "queries": [], "next_before": None,
    }  # fmt: skip
    chat_id = uuid.uuid4()
    job = job_in(client, chat_id, text="golf\n  courses   in MA").json()
    agent = call(client, chats(client).message_for_job, job["job_id"])
    call(client, chats(client).update_message, agent.id, cost_usd=0.12)
    u = client.get(f"{V1}/usage").json()
    assert (u["total_usd"], u["last_7_days_usd"]) == (0.12, 0.12)
    assert u["queries"][0]["query"] == "golf courses in MA"
    assert u["queries"][0]["cost_usd"] == 0.12
    assert client.get(f"{V1}/usage?limit=1").json()["next_before"] == u["queries"][0]["created_at"]


def _file(chat_id, message_id, content=b"%PDF-1.3 report", name="earthgrep-golf-courses-round-1.pdf"):
    return a.ChatFile(
        id=a.new_id(), chat_id=chat_id, message_id=message_id, job_id="j", user_id="u-ada", format=a.FileFormat.pdf,
        name=name, media_type="application/pdf", size=len(content), round=1, places=12, created_at=now(),
    )  # fmt: skip


def test_chat_files_download_for_their_owner_only(env, accounts):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id).json()["job_id"]
    agent = call(client, chats(client).message_for_job, job_id)
    f = _file(chat_id, agent.id, name='golf "x"/../report.pdf')
    call(client, chats(client).add_file, f, b"%PDF-1.3 report")
    r = client.get(f"{V1}/chats/{chat_id}/files/{f.id}")
    assert (r.status_code, r.content) == (200, b"%PDF-1.3 report")
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == 'attachment; filename="golf__x__.._report.pdf"'
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == "sandbox"
    assert "no-store" in r.headers["cache-control"]
    assert_error(client.get(f"{V1}/chats/{uuid.uuid4()}/files/{f.id}"), 404, "not_found")  # another chat's path
    assert_error(client.get(f"{V1}/chats/{chat_id}/files/{uuid.uuid4()}"), 404, "not_found")
    client.cookies.clear()
    assert client.get(f"{V1}/chats/{chat_id}/files/{f.id}").status_code == 401
    add_bob(client, accounts)
    login(client, email="bob@example.com")
    assert_error(client.get(f"{V1}/chats/{chat_id}/files/{f.id}"), 404, "not_found")  # Ada's file


def test_job_history_keeps_the_files(env):
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id, text="a PDF report please").json()["job_id"]
    st = chats(client)
    agent = call(client, st.message_for_job, job_id)
    f = _file(chat_id, agent.id)
    call(client, st.add_file, f, b"%PDF-1.3 report")
    call(client, st.update_message, agent.id, status=a.MessageStatus.done, kind=a.FinalKind.reply,
         text="The PDF report is under this answer.", finished_at=now())  # fmt: skip
    call(client, store.set_status, client.app.state.redis, job_id, "done")
    call(client, client.app.state.redis.flushall)
    g = client.get(f"{V1}/jobs/{job_id}").json()
    assert [e["type"] for e in g["events"]] == ["status", "file", "final"]
    d = g["events"][1]["data"]
    assert (d["file_id"], d["name"], d["places"]) == (str(f.id), f.name, 12)
    assert d["url"] == f"/api/v1/chats/{chat_id}/files/{f.id}"
    assert client.get(d["url"]).content == b"%PDF-1.3 report"


def test_agent_is_default_only(env):
    """Only `default` is accepted; an old chat whose row still names the removed agent reads as `default`."""
    client, _, _ = env
    login(client)
    cid = uuid.uuid4()
    body = {"text": "pools in Barnstable", "conversation_id": str(cid), "client_msg_id": str(uuid.uuid4()),
            "agent": "default"}  # fmt: skip
    r = client.post(f"{V1}/jobs", json=body, headers=H)
    assert r.status_code == 202
    assert call(client, store.get_meta, client.app.state.redis, r.json()["job_id"])["agent"] == "default"
    for bad in ("massachusetts", "mars"):
        other = body | {"client_msg_id": str(uuid.uuid4()), "agent": bad}
        assert client.post(f"{V1}/jobs", json=other, headers=H).status_code == 422
    old = chats(client).chats[cid]
    old.__dict__["agent"] = "massachusetts"  # as an old DB row may hold it (migration 0015)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # pydantic warns when it dumps the raw string
        assert client.get(f"{V1}/chats").json()["chats"][0]["agent"] == "default"
        assert client.get(f"{V1}/chats/{cid}").json()["chat"]["agent"] == "default"


def test_chat_detail_shows_what_an_energy_show_stored(env):
    """A show with an energy filter stored the places it kept: the reopened chat lists exactly those."""
    client, _, _ = env
    login(client)
    chat_id = uuid.uuid4()
    job_id = job_in(client, chat_id).json()["job_id"]
    s, ps, _ = seed_search(client, chat_id, job_id)
    step = a.Step(
        id=a.new_id(), job_id=job_id, user_id="u-ada", chat_id=chat_id, search_id=s.id, seq=2,
        kind=a.StepKind.tool_call, name="show", input={"search_id": "s1", "energy": {"kinds": ["solar"], "min_mw": 50}},
        output={"status": "ok", "round": 1, "shown": 1, "note": "energy (> 50 MW): 1 of 3 kept",
                "energy_place_ids": [str(ps[3].id)], "energy_facts": {}},
        status=a.ToolStatus.ok, started_at=now() + timedelta(seconds=1),
    )  # fmt: skip
    call(client, chats(client).add_step, step)
    (sd,) = client.get(f"{V1}/chats/{chat_id}").json()["searches"]
    assert sd["shown"]["place_ids"] == [str(ps[3].id)]  # not the tier rebuild (which would also keep ps[1])
    assert sd["shown"]["note"] == "energy (> 50 MW): 1 of 3 kept"
    assert sd["shown"]["total"] == 3
