from datetime import UTC, datetime, timedelta

import fakeredis
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from earthgrep_api import accounts as acc
from earthgrep_api.app import create_app
from earthgrep_api.settings import ApiSettings

from .conftest import PASSWORD, MemoryAccounts

H = {"X-Earthgrep-Client": "web/1"}
SETUP_PW = "shared setup pw"


def make_client(tmp_path, accounts):
    settings = ApiSettings(
        _env_file=None,
        app_password_hash=PasswordHasher().hash(SETUP_PW),
        session_secret="test-secret",
        frontend_dist=tmp_path / "dist",
    )
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None, accounts=accounts)
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def client(tmp_path, accounts):
    with make_client(tmp_path, accounts) as c:
        yield c


def login(c, email="ada@example.com", password=PASSWORD):
    return c.post("/api/v1/session", json={"email": email, "password": password}, headers=H)


def invite(c, email, role="member"):
    r = c.post("/api/v1/invites", json={"email": email, "role": role}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def accept(c, path, password="a long password", name="Bob"):
    body = {"password": password} | ({"name": name} if name else {})
    return c.post(f"/api/v1{path.replace('/invite/', '/invites/')}/accept", json=body, headers=H)


def code(r):
    return r.json()["error"]["code"]


# ---- first admin ----------------------------------------------------------------------------------------------------


def test_first_admin_setup(tmp_path):
    with make_client(tmp_path, MemoryAccounts()) as c:
        assert c.get("/api/v1/session").json()["setup_required"] is True
        body = {"setup_password": "wrong", "email": "Linus@Example.com", "name": "Linus", "password": "a long password"}
        r = c.post("/api/v1/session/setup", json=body, headers=H)
        assert (r.status_code, code(r)) == (401, "invalid_password")
        r = c.post("/api/v1/session/setup", json=body | {"password": "short"}, headers=H)
        assert r.status_code == 422
        r = c.post("/api/v1/session/setup", json=body | {"setup_password": SETUP_PW}, headers=H)
        assert r.status_code == 204, r.text
        s = c.get("/api/v1/session").json()
        assert s["user"]["email"] == "linus@example.com"
        assert s["user"]["role"] == "admin"
        c.cookies.clear()
        assert c.get("/api/v1/session").json()["setup_required"] is False
        r = c.post("/api/v1/session/setup", json=body | {"setup_password": SETUP_PW, "email": "x@y.z"}, headers=H)
        assert (r.status_code, code(r)) == (409, "conflict")  # only once


# ---- invites --------------------------------------------------------------------------------------------------------


def test_invite_creates_account(client, accounts):
    login(client)
    inv = invite(client, "Bob@Example.com")
    assert inv["kind"] == "invite"
    assert inv["email"] == "bob@example.com"
    assert inv["path"].startswith("/invite/")
    token = inv["path"].removeprefix("/invite/")
    assert all(token not in h for h in accounts.invites)  # only the hash is stored
    client.cookies.clear()

    info = client.get(f"/api/v1/invites/{token}").json()
    assert info["kind"] == "invite"
    assert info["email"] == "bob@example.com"
    r = accept(client, inv["path"], name=None)
    assert r.status_code == 422  # an invite needs a name
    assert accept(client, inv["path"]).status_code == 204
    s = client.get("/api/v1/session").json()
    assert (s["user"]["email"], s["user"]["name"], s["user"]["role"]) == ("bob@example.com", "Bob", "member")

    assert client.get(f"/api/v1/invites/{token}").status_code == 404  # used up
    assert code(accept(client, inv["path"])) == "not_found"
    client.cookies.clear()
    assert login(client, "bob@example.com", "a long password").status_code == 204


def test_reset_link_sets_new_password_and_ends_old_sessions(tmp_path, accounts):
    with make_client(tmp_path, accounts) as admin, make_client(tmp_path, accounts) as bob:
        login(admin)
        accept(bob, invite(admin, "bob@example.com")["path"])
        assert bob.get("/api/v1/regions").status_code == 200

        reset = invite(admin, "bob@example.com")
        assert reset["kind"] == "reset"
        with make_client(tmp_path, accounts) as phone:  # bob opens the link somewhere else
            assert accept(phone, reset["path"], "new password!", None).status_code == 204
            assert phone.get("/api/v1/session").json()["user"]["email"] == "bob@example.com"
        bob.app.state.users.ttl_s = 0  # as on another App VM once the cache entry is 30 s old
        assert bob.get("/api/v1/regions").status_code == 401  # the old cookie's session_version is stale
        assert login(bob, "bob@example.com", "a long password").status_code == 401
        assert login(bob, "bob@example.com", "new password!").status_code == 204


def test_expired_invite(client, accounts):
    token, th = acc.new_token()
    past = datetime.now(UTC) - timedelta(minutes=1)
    accounts.invites[th] = acc.Invite(
        kind="invite", email="x@example.com", role="member", user_id=None, expires_at=past
    )
    assert client.get(f"/api/v1/invites/{token}").status_code == 404
    assert code(accept(client, f"/invite/{token}")) == "not_found"
    assert client.get("/api/v1/invites/garbage").status_code == 404


def test_invite_for_email_that_signed_up_meanwhile(client, accounts):
    login(client)
    a = invite(client, "bob@example.com")
    b_token, b_hash = acc.new_token()
    accounts.invites[b_hash] = accounts.invites[acc.token_hash(a["path"].removeprefix("/invite/"))]
    client.cookies.clear()
    assert accept(client, a["path"]).status_code == 204
    client.cookies.clear()
    assert code(accept(client, f"/invite/{b_token}")) == "conflict"


# ---- admin ----------------------------------------------------------------------------------------------------------


def test_members_cannot_administer(client):
    login(client)
    accept(client, invite(client, "bob@example.com")["path"])  # now logged in as bob
    assert code(client.get("/api/v1/users")) == "forbidden"
    assert code(client.post("/api/v1/invites", json={"email": "c@example.com"}, headers=H)) == "forbidden"
    client.cookies.clear()
    assert code(client.get("/api/v1/users")) == "unauthenticated"


def test_admin_lists_disables_and_promotes(tmp_path, accounts):
    with make_client(tmp_path, accounts) as admin:
        bob = TestClient(admin.app, base_url="https://testserver")  # same App VM, another browser
        bob.portal = admin.portal  # same event loop (fakeredis is bound to it)
        login(admin)
        accept(bob, invite(admin, "bob@example.com")["path"])
        users = admin.get("/api/v1/users").json()["users"]
        assert [u["email"] for u in users] == ["ada@example.com", "bob@example.com"]
        bob_id = users[1]["id"]

        r = admin.patch(f"/api/v1/users/{bob_id}", json={"status": "disabled"}, headers=H)
        assert r.json()["status"] == "disabled"
        assert bob.get("/api/v1/regions").status_code == 401  # signed out at once on this VM
        r = login(bob, "bob@example.com", "a long password")
        assert (r.status_code, code(r)) == (403, "forbidden")
        reset = invite(admin, "bob@example.com")
        assert code(accept(bob, reset["path"], "new password!", None)) == "forbidden"  # a reset does not re-enable

        admin.patch(f"/api/v1/users/{bob_id}", json={"status": "active", "role": "admin"}, headers=H)
        assert login(bob, "bob@example.com", "new password!").status_code == 204
        assert bob.get("/api/v1/users").status_code == 200

        me = users[0]["id"]
        r = admin.patch(f"/api/v1/users/{me}", json={"status": "disabled"}, headers=H)
        assert (r.status_code, code(r)) == (409, "conflict")
        r = admin.patch(f"/api/v1/users/{me}", json={"role": "member"}, headers=H)
        assert (r.status_code, code(r)) == (409, "conflict")
        assert admin.patch("/api/v1/users/nope", json={"role": "member"}, headers=H).status_code == 404


async def test_user_cache_expires(accounts):
    cache = acc.UserCache(accounts, ttl_s=0)
    assert (await cache.get("u-ada")).status == "active"
    await accounts.update_user("u-ada", status="disabled")
    assert (await cache.get("u-ada")).status == "disabled"
    assert await cache.get("missing") is None


def test_verify_password():
    h = acc.hash_password("a long password")
    assert acc.verify_password("a long password", h)
    assert not acc.verify_password("nope", h)
    assert not acc.verify_password("not a password", None)
    assert not acc.verify_password("x", "not-a-hash")
