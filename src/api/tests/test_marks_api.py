"""The user's yes/no marks on places (PUT /searches/{id}/places/{id}/mark, API 1.3.2), on memory and postgres stores."""

import uuid
from collections.abc import Iterator

import fakeredis
import pytest
from fastapi.testclient import TestClient

from earthgrep import agent_schemas as a
from earthgrep.chats import InMemoryChatStore, latest_labels, utcnow
from earthgrep.testing import fresh_database, postgres_server
from earthgrep_api.app import create_app
from earthgrep_api.settings import ApiSettings

from .test_app import H, assert_error, login

V1 = "/api/v1"


@pytest.fixture(scope="module")
def pg() -> Iterator[str | None]:
    with postgres_server() as dsn:
        yield dsn


@pytest.fixture(params=["memory", "postgres"])
def client(request, pg, tmp_path, accounts):
    store = None
    if request.param == "postgres":
        if pg is None:
            pytest.skip("no postgres: set EARTHGREP_TEST_PG_DSN or start docker")

        async def connect():
            from earthgrep.chats_pg import PostgresChatStore
            from earthgrep.db import migrate

            dsn = await fresh_database(pg)
            await migrate(dsn)
            return await PostgresChatStore.connect(dsn)

    settings = ApiSettings(_env_file=None, session_secret="s", frontend_dist=tmp_path, require_search=False)

    async def enqueue(job_id):
        pass

    with TestClient(
        create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=enqueue, accounts=accounts, chats=None),
        base_url="https://testserver",
    ) as c:
        store = c.portal.call(connect) if request.param == "postgres" else InMemoryChatStore()
        c.app.state.v1.state.chats = store
        yield c
        if request.param == "postgres":
            c.portal.call(store.close)


def seed(c):
    """Ada's chat with a search and two result places; Haiku said sure_no about the first."""
    st = c.app.state.v1.state.chats
    run = c.portal.call
    chat = run(lambda: st.create_chat("u-ada", title="Golf"))
    s = run(lambda: st.open_search(chat.id, "Golf courses"))
    ps = [a.Place(id=a.new_id(), search_id=s.id, origin="result", source="search", lon=-71, lat=42, created_at=utcnow())
          for _ in range(2)]  # fmt: skip
    run(lambda: st.add_places(ps))
    no = a.CheckLabel.sure_no
    haiku = a.Label(id=a.new_id(), search_id=s.id, place_id=ps[0].id, label=no, score=no.score,
                    source=a.LabelSource.haiku, lon=-71, lat=42, created_at=utcnow())  # fmt: skip
    run(lambda: st.add_labels([haiku]))
    return chat, s, ps


def mark(c, s, p, m):
    return c.put(f"{V1}/searches/{s.id}/places/{p.id}/mark", json={"mark": m}, headers=H)


def test_mark_yes_no_clear(client, accounts):
    login(client)
    chat, s, ps = seed(client)
    r = mark(client, s, ps[0], "yes")
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["mark"], got["haiku_tier"], got["haiku_score"]) == ("yes", "sure_no", -1)
    assert (got["tier"], got["score"]) == ("sure_yes", 1)  # the user's mark wins
    labels = client.portal.call(lambda: client.app.state.v1.state.chats.labels_for_search(s.id))
    assert latest_labels(labels)[ps[0].id].source is a.LabelSource.user  # refine and find_feedback see it
    assert mark(client, s, ps[0], "no").json()["mark"] == "no"  # a new mark replaces the old one
    r = mark(client, s, ps[1], "no").json()
    assert (r["haiku_tier"], r["tier"]) == ("unchecked", "sure_no")
    d = client.get(f"{V1}/chats/{chat.id}").json()["searches"][0]
    assert sorted((m["place_id"], m["mark"]) for m in d["marks"]) == sorted(
        [(str(ps[0].id), "no"), (str(ps[1].id), "no")]
    )
    r = mark(client, s, ps[0], "clear").json()
    assert (r["mark"], r["tier"]) == (None, "sure_no")  # back to Haiku's label
    assert len(client.get(f"{V1}/chats/{chat.id}").json()["searches"][0]["marks"]) == 1
    assert_error(mark(client, s, ps[0], "maybe"), 422, "validation_error")
    assert_error(client.put(f"{V1}/searches/{s.id}/places/{uuid.uuid4()}/mark", json={"mark": "yes"}, headers=H),
                 404, "not_found")  # fmt: skip


def test_other_users_search_is_404(client, accounts):
    login(client)
    _, s, ps = seed(client)
    client.cookies.clear()
    pw = accounts.users["u-ada"].password_hash
    client.portal.call(
        lambda: accounts.create_user(email="bob@example.com", name="Bob", password_hash=pw, role="member")
    )
    login(client, email="bob@example.com")
    assert_error(mark(client, s, ps[0], "yes"), 404, "not_found")
    assert_error(client.put(f"{V1}/searches/{uuid.uuid4()}/places/{ps[0].id}/mark", json={"mark": "no"}, headers=H),
                 404, "not_found")  # fmt: skip
    client.cookies.clear()
    assert_error(mark(client, s, ps[0], "yes"), 401, "unauthenticated")
