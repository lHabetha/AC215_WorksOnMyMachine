"""API keys and the agent API (earthgrep_api.agent_api): one key per account, the $2 hard cap, one message at a time,
and the answer as text plus the results as JSON."""

import uuid

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient

from earthgrep import agent_schemas as a
from earthgrep import jobs as store
from earthgrep.chats import utcnow
from earthgrep_api import apikeys as ak
from earthgrep_api.app import create_app
from earthgrep_api.settings import ApiSettings

from .test_app import HASH, H, assert_error, login, search_transport
from .test_chats_api import call, seed_search

V1 = "/api/v1"


@pytest.fixture
def api(tmp_path, accounts, monkeypatch):
    monkeypatch.setenv("AGENT_HARNESS", "v2")
    state = {"search": "up", "enqueued": []}
    settings = ApiSettings(_env_file=None, app_password_hash=HASH, session_secret="s", frontend_dist=tmp_path / "d",
                           jobs_per_user_hour=5, public_url="https://dev.example.com")  # fmt: skip
    keys = ak.MemoryApiKeys()

    async def enqueue(job_id):
        state["enqueued"].append(job_id)

    http = httpx.AsyncClient(transport=search_transport(state))
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=enqueue, http=http, accounts=accounts,
                     api_keys=keys)  # fmt: skip
    with TestClient(app, base_url="https://testserver") as client:
        yield client, state, keys


def make_key(client):
    login(client)
    r = client.post(f"{V1}/api-key", headers=H)
    assert r.status_code == 201, r.text
    client.cookies.clear()  # the agent routes must work on the key alone
    return r.json()["key"]


def ask(client, key, text="golf courses in Massachusetts", **kw):
    body = {"agent": "default", "text": text, "wait_s": 0} | kw
    return client.post(f"{V1}/agent/messages", json=body, headers={"Authorization": f"Bearer {key}"})


def finish(client, job_id, text="Found 2 golf courses.", search_id=None, cost=0.4, kind=a.FinalKind.results):
    """What the worker does at the end of a message: the agent message, then the job's status."""
    st = client.app.state.v1.state.chats
    r = client.app.state.v1.state.redis
    m = call(client, st.message_for_job, job_id)
    call(client, st.update_message, m.id, status=a.MessageStatus.done, kind=kind, text=text, cost_usd=cost,
         search_id=search_id, finished_at=utcnow())  # fmt: skip
    call(client, store.set_status, r, job_id, "done")


def test_key_lifecycle(api):
    client, _, keys = api
    assert_error(client.get(f"{V1}/api-key"), 401, "unauthenticated")
    login(client)
    k = client.get(f"{V1}/api-key").json()
    assert (k["exists"], k["prefix"], k["limit_usd"], k["spent_usd"], k["left_usd"]) == (False, None, 2.0, 0.0, 2.0)
    assert_error(client.post(f"{V1}/api-key"), 422, "validation_error")  # the client header is required
    made = client.post(f"{V1}/api-key", headers=H).json()
    assert made["key"].startswith("eg_")
    assert len(made["key"]) > 40
    assert made["prefix"] == made["key"][:10]
    assert made["exists"]
    got = client.get(f"{V1}/api-key").json()
    assert "key" not in got
    assert got["prefix"] == made["prefix"]
    assert ask(client, made["key"]).status_code == 202

    keys.costs.update({j: 0.5 for j in keys.jobs})
    again = client.post(f"{V1}/api-key", headers=H).json()  # regenerate: the old key stops, the spend stays
    assert again["key"] != made["key"]
    assert (again["spent_usd"], again["left_usd"]) == (0.5, 1.5)
    assert_error(ask(client, made["key"]), 401, "unauthenticated")
    assert client.delete(f"{V1}/api-key", headers=H).status_code == 204
    assert client.get(f"{V1}/api-key").json()["exists"] is False
    assert_error(ask(client, again["key"]), 401, "unauthenticated")


def test_bad_keys_and_bodies(api):
    client, state, _ = api
    key = make_key(client)
    assert_error(ask(client, "eg_" + "x" * 43), 401, "unauthenticated")
    assert_error(ask(client, key.replace("eg_", "xx_")), 401, "unauthenticated")
    no_agent = {"text": "golf", "wait_s": 0}
    r = client.post(f"{V1}/agent/messages", json=no_agent, headers={"Authorization": f"Bearer {key}"})
    assert_error(r, 422, "validation_error")  # agent is required
    assert_error(ask(client, key, agent="mars"), 422, "validation_error")
    assert_error(ask(client, key, wait_s=61), 422, "validation_error")
    state["search"] = "down"
    assert_error(ask(client, key), 503, "search_unavailable")
    assert state["enqueued"] == []


def test_message_answer_and_results(api):
    client, state, keys = api
    key = make_key(client)
    r = ask(client, key)
    assert r.status_code == 202, r.text
    q = r.json()
    job_id = q["message_id"]
    assert state["enqueued"] == [job_id]
    assert (q["status"], q["agent"], q["text"], q["results"]) == ("queued", "default", None, None)
    assert q["app_url"] == f"https://dev.example.com/app/c/{q['chat_id']}"
    assert q["key"] == {"spent_usd": 0.0, "limit_usd": 2.0, "left_usd": 2.0}
    meta = call(client, store.get_meta, client.app.state.v1.state.redis, job_id)
    assert meta["options"] == {"agent": "default", "budget_usd": 2.0, "via": "api_key"}
    assert meta["user_id"] == "u-ada"

    s, _, _ = seed_search(client, uuid.UUID(q["chat_id"]), job_id)
    keys.costs[job_id] = 0.4
    finish(client, job_id, search_id=s.id)
    auth = {"Authorization": f"Bearer {key}"}
    done = client.get(f"{V1}/agent/messages/{job_id}", headers=auth)
    assert done.status_code == 200, done.text
    d = done.json()
    assert (d["status"], d["text"], d["kind"], d["cost_usd"]) == ("done", "Found 2 golf courses.", "results", 0.4)
    res = d["results"]  # by default what the map shows: the show step's default filter drops the sure_no
    assert (res["selection"], res["count"], res["total"]) == ("shown", 2, 3)
    assert "AlphaEarth" in res["attribution"]
    assert [(r["rank"], r["tier"]) for r in res["results"]] == [(1, "sure_yes"), (3, "unchecked")]
    first = res["results"][0]
    assert (first["lon"], first["lat"]) == (-71, 42)
    every = client.get(f"{V1}/agent/messages/{job_id}?results=all", headers=auth).json()["results"]
    assert (every["selection"], every["count"], every["total"]) == ("all", 3, 3)
    assert [r["rank"] for r in every["results"]] == [1, 2, 3]
    assert d["key"] == {"spent_usd": 0.4, "limit_usd": 2.0, "left_usd": 1.6}

    # a follow-up in the same chat; its budget is what the key has left
    r2 = ask(client, key, text="and in Maine", chat_id=q["chat_id"])
    assert r2.status_code == 202
    assert r2.json()["chat_id"] == q["chat_id"]
    meta2 = call(client, store.get_meta, client.app.state.v1.state.redis, r2.json()["message_id"])
    assert meta2["options"]["budget_usd"] == 1.6
    login(client)  # the API chat is in the app's chat list too
    assert [c["id"] for c in client.get(f"{V1}/chats").json()["chats"]] == [q["chat_id"]]


def test_shown_results_come_yes_first(api):
    client, _, _ = api
    key = make_key(client)
    q = ask(client, key).json()
    _, ps, _ = seed_search(client, uuid.UUID(q["chat_id"]), q["message_id"])
    st = client.app.state.v1.state.chats
    later = [
        a.Label(id=a.new_id(), search_id=ps[i].search_id, place_id=ps[i].id, label=a.CheckLabel(lab), lon=-71, lat=42,
                score=a.CHECK_SCORES[a.CheckLabel(lab)], source=a.LabelSource.haiku, created_at=utcnow())
        for i, lab in ((1, "unsure"), (3, "likely_yes"))
    ]  # fmt: skip
    call(client, st.add_labels, later)  # rank 1 is now unsure, rank 3 likely_yes
    finish(client, q["message_id"], search_id=ps[0].search_id)
    r = client.get(f"{V1}/agent/messages/{q['message_id']}", headers={"Authorization": f"Bearer {key}"}).json()
    assert [(x["rank"], x["tier"]) for x in r["results"]["results"]] == [(3, "likely_yes"), (1, "unsure")]


def test_shown_results_list_the_unsure_examples_like_the_map(api):
    """show puts the search's unsure examples on the map after the round's places, and the agent's text counts them:
    the answer lists them too (example=True, ref e1), the export of the round (results=all) does not."""
    client, _, _ = api
    key = make_key(client)
    q = ask(client, key).json()
    _, ps, _ = seed_search(client, uuid.UUID(q["chat_id"]), q["message_id"])  # ps[0] is the example
    st = client.app.state.v1.state.chats
    unsure = a.Label(id=a.new_id(), search_id=ps[0].search_id, place_id=ps[0].id, label=a.CheckLabel.unsure, lon=-71,
                     lat=42, score=0.0, source=a.LabelSource.haiku, created_at=utcnow())  # fmt: skip
    call(client, st.add_labels, [unsure])
    finish(client, q["message_id"], search_id=ps[0].search_id)
    auth = {"Authorization": f"Bearer {key}"}
    res = client.get(f"{V1}/agent/messages/{q['message_id']}", headers=auth).json()["results"]
    assert [(x["ref"], x["tier"], x["example"]) for x in res["results"]] == [
        ("r1.1", "sure_yes", False), ("r1.3", "unchecked", False), ("e1", "unsure", True)
    ]  # fmt: skip
    assert (res["count"], res["total"], res["results"][-1]["rank"]) == (3, 3, 4)
    every = client.get(f"{V1}/agent/messages/{q['message_id']}?results=all", headers=auth).json()["results"]
    assert [x["ref"] for x in every["results"]] == ["r1.1", "r1.2", "r1.3"]


def test_one_message_at_a_time(api):
    client, state, _ = api
    key = make_key(client)
    first = ask(client, key).json()["message_id"]
    err = assert_error(ask(client, key), 409, "busy")
    assert err["details"]["message_id"] == first
    assert len(state["enqueued"]) == 1
    finish(client, first)
    assert ask(client, key).status_code == 202  # the first one ended: the lock is free again


def test_spend_cap_is_hard(api):
    client, _, keys = api
    key = make_key(client)
    first = ask(client, key).json()["message_id"]
    keys.costs[first] = 1.96
    finish(client, first)
    assert_error(ask(client, key), 402, "spend_limit_reached")
    keys.costs[first] = 1.90
    r = ask(client, key)
    assert r.status_code == 202
    meta = call(client, store.get_meta, client.app.state.v1.state.redis, r.json()["message_id"])
    assert meta["options"]["budget_usd"] == pytest.approx(0.1)


def test_other_accounts_messages_are_404(api, accounts):
    client, _, _ = api
    key = make_key(client)
    job_id = ask(client, key).json()["message_id"]
    pw = accounts.users["u-ada"].password_hash
    call(client, accounts.create_user, email="bob@example.com", name="Bob", password_hash=pw, role="member")
    login(client, email="bob@example.com")
    bob = client.post(f"{V1}/api-key", headers=H).json()["key"]
    r = client.get(f"{V1}/agent/messages/{job_id}", headers={"Authorization": f"Bearer {bob}"})
    assert_error(r, 404, "not_found")


def test_unverified_account_is_refused(api, accounts):
    from dataclasses import replace

    client, state, _ = api
    key = make_key(client)
    accounts.users["u-ada"] = replace(accounts.users["u-ada"], email_verified_at=None)
    client.app.state.v1.state.users._d.clear()  # the 30 s user cache
    assert_error(ask(client, key), 403, "email_unverified")
    assert state["enqueued"] == []


def test_ms2_harness_refuses(tmp_path, accounts):
    settings = ApiSettings(_env_file=None, session_secret="s", frontend_dist=tmp_path, require_search=False)
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None, accounts=accounts)
    with TestClient(app, base_url="https://testserver") as client:
        key = make_key(client)
        assert_error(ask(client, key), 503, "agent_unavailable")


def test_massachusetts_agent_and_its_chat(api):
    client, _, _ = api
    key = make_key(client)
    r = ask(client, key, agent="massachusetts")
    assert r.status_code == 202, r.text
    q = r.json()
    assert q["agent"] == "massachusetts"
    meta = call(client, store.get_meta, client.app.state.v1.state.redis, q["message_id"])
    assert meta["agent"] == "massachusetts"  # the worker runs the chat's agent
    finish(client, q["message_id"])
    # the first message fixed the chat's agent: a follow-up for another agent is refused, and nothing is queued
    assert_error(ask(client, key, chat_id=q["chat_id"]), 409, "agent_mismatch")
    assert ask(client, key, agent="massachusetts", chat_id=q["chat_id"]).status_code == 202
