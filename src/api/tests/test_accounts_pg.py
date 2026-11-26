"""PgAccounts against a real Postgres (the same behaviour MemoryAccounts fakes for the API tests). Needs an empty
scratch database: EARTHGREP_TEST_PG_DSN=postgresql://postgres@127.0.0.1:5439/egtest uv run pytest -m postgres"""

import os
from datetime import UTC, datetime, timedelta

import pytest

from earthgrep import db
from earthgrep_api import accounts as acc

DSN = os.environ.get("EARTHGREP_TEST_PG_DSN")
pytestmark = [pytest.mark.postgres, pytest.mark.skipif(not DSN, reason="EARTHGREP_TEST_PG_DSN not set")]


@pytest.fixture
async def store():
    import asyncpg

    assert DSN
    conn = await asyncpg.connect(DSN)
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await conn.close()
    assert "0003_users.sql" in await db.migrate(DSN)
    assert await db.migrate(DSN) == []  # twice is a no-op
    s = acc.PgAccounts(DSN)
    await s.open()
    yield s
    await s.close()


async def test_users(store):
    assert await store.count_users() == 0
    a = await store.create_user(
        email="Ada@Example.com", name="Ada", password_hash="h1", role="admin", only_if_empty=True
    )
    assert a is not None
    assert (a.email, a.session_version, a.status) == ("ada@example.com", 1, "active")
    assert (
        await store.create_user(email="b@x.io", name="B", password_hash="h", role="admin", only_if_empty=True) is None
    )
    with pytest.raises(acc.EmailTaken):
        await store.create_user(email="ADA@example.com", name="Ada 2", password_hash="h", role="member")
    b = await store.create_user(email="b@x.io", name="B", password_hash="h2", role="member")
    assert b is not None
    assert (await store.by_email(" B@X.IO ")) == b
    assert (await store.by_id(a.id)).password_hash == "h1"
    assert [u.email for u in await store.list_users()] == ["ada@example.com", "b@x.io"]

    u = await store.update_user(b.id, role="admin")
    assert (u.role, u.session_version) == ("admin", 1)  # a role change keeps sessions
    u = await store.update_user(b.id, status="disabled")
    assert (u.status, u.session_version) == ("disabled", 2)
    u = await store.update_user(b.id, password_hash="h3")
    assert (u.password_hash, u.session_version, u.status) == ("h3", 3, "disabled")
    assert await store.update_user("nope", role="member") is None
    await store.touch_login(a.id)
    assert (await store.by_id(a.id)).last_login_at is not None


async def test_invites(store):
    a = await store.create_user(email="a@x.io", name="A", password_hash="h", role="admin")
    later = datetime.now(UTC) + timedelta(days=7)
    inv = acc.Invite(kind="invite", email="New@X.io", role="member", user_id=None, expires_at=later)
    await store.create_invite("t1", inv, created_by=a.id)
    got = await store.get_invite("t1")
    assert got is not None
    assert got.email == "new@x.io"
    assert got.usable()
    assert await store.claim_invite("t1") is True
    assert await store.claim_invite("t1") is False  # once
    assert not (await store.get_invite("t1")).usable()
    assert await store.get_invite("t2") is None

    old = acc.Invite(kind="reset", email="a@x.io", role="admin", user_id=a.id, expires_at=datetime.now(UTC))
    await store.create_invite("t3", old, created_by=a.id)
    assert await store.claim_invite("t3") is False  # expired


def test_api_on_postgres(store, tmp_path):
    """The API's own lifespan: migrations, the asyncpg pool, first admin, invite, login."""
    import fakeredis
    from argon2 import PasswordHasher
    from fastapi.testclient import TestClient

    from earthgrep_api.app import create_app
    from earthgrep_api.settings import ApiSettings

    h = {"X-Earthgrep-Client": "web/1"}
    settings = ApiSettings(
        _env_file=None, DATABASE_URL=DSN, app_password_hash=PasswordHasher().hash("setup pw"), frontend_dist=tmp_path
    )
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None)
    with TestClient(app, base_url="https://testserver") as c:
        assert c.get("/api/v1/session").json()["setup_required"] is True
        body = {"setup_password": "setup pw", "email": "linus@x.io", "name": "Linus", "password": "a long password"}
        assert c.post("/api/v1/session/setup", json=body, headers=h).status_code == 204
        path = c.post("/api/v1/invites", json={"email": "bob@x.io"}, headers=h).json()["path"]
        c.cookies.clear()
        r = c.post(
            f"/api/v1/invites/{path.split('/')[-1]}/accept",
            json={"name": "Bob", "password": "bobs password"},
            headers=h,
        )
        assert r.status_code == 204
        assert c.get("/api/v1/session").json()["user"]["email"] == "bob@x.io"
        c.cookies.clear()
        r = c.post("/api/v1/session", json={"email": "linus@x.io", "password": "a long password"}, headers=h)
        assert r.status_code == 204
        assert len(c.get("/api/v1/users").json()["users"]) == 2


async def test_email_verification(store):
    a = await store.create_user(email="a@x.io", name="A", password_hash="h", role="admin")
    assert a.email_verified  # every way in but open sign-up counts as verified
    b = await store.create_user(email="b@x.io", name="B", password_hash="h", role="member", verified=False)
    assert (b.email_verified_at, b.session_version) == (None, 1)
    u = await store.update_user(b.id, email_verified=True)
    first = u.email_verified_at
    assert first is not None
    assert u.session_version == 1  # verifying keeps sessions
    u = await store.update_user(b.id, email_verified=True)
    assert u.email_verified_at == first  # a second link keeps the first time
    assert (await store.update_user(b.id, role="admin")).email_verified_at == first
    assert (await store.update_user(b.id, email_verified=False)).email_verified_at is None


async def test_migration_0014_marks_existing_accounts_verified(store):
    """Accounts from before email verification (email_verified_at NULL) must not be locked out by the migration."""
    import asyncpg

    old = await store.create_user(email="old@x.io", name="Old", password_hash="h", role="member", verified=False)
    assert DSN
    conn = await asyncpg.connect(DSN)
    await conn.execute("DELETE FROM schema_migrations WHERE name = '0014_email_verified.sql'")
    await conn.close()
    assert await db.migrate(DSN) == ["0014_email_verified.sql"]
    assert (await store.by_id(old.id)).email_verified_at == old.created_at
