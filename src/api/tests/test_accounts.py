import time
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


class FakeMailer:
    def __init__(self):
        self.sent = []

    async def send_reset(self, to, link):
        self.sent.append((to, link))

    async def send_verify(self, to, link):
        self.sent.append((to, link))


def make_client(tmp_path, accounts, mailer=None, **overrides):
    base = {"session_secret": "test-secret", "public_url": "https://dev.example.com/"}
    settings = ApiSettings(
        _env_file=None,
        app_password_hash=PasswordHasher().hash(SETUP_PW),
        frontend_dist=tmp_path / "dist",
        **(base | overrides),
    )
    fake_mail = mailer or FakeMailer()
    app = create_app(
        settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None, accounts=accounts, mailer=fake_mail
    )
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
        r = c.post("/api/v1/session/setup", json=body | {"password": "abc"}, headers=H)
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


# ---- open sign-up and forgot password -------------------------------------------------------------------------------


def signup(c, email="new@example.com", password="abcd"):
    return c.post("/api/v1/session/signup", json={"email": email, "password": password}, headers=H)


def forgot(c, email):
    return c.post("/api/v1/session/forgot", json={"email": email}, headers=H)


def wait_for(cond):
    for _ in range(200):
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out")


def test_signup_makes_a_member_and_logs_in(client):
    r = signup(client, "New.Person@Example.com")
    assert r.status_code == 204, r.text
    u = client.get("/api/v1/session").json()["user"]
    assert (u["email"], u["name"], u["role"]) == ("new.person@example.com", "new.person", "member")
    assert u["email_verified"] is False
    client.cookies.clear()
    assert login(client, "new.person@example.com", "abcd").status_code == 204


def test_signup_refuses_a_taken_email_short_password_and_when_closed(tmp_path, client, accounts):
    assert signup(client).status_code == 204
    client.cookies.clear()
    r = signup(client, "NEW@example.com")
    assert (r.status_code, code(r)) == (409, "conflict")
    assert signup(client, "other@example.com", "abc").status_code == 422
    with make_client(tmp_path, accounts, signup_open=False) as c:
        r = signup(c, "other@example.com")
        assert (r.status_code, code(r)) == (403, "forbidden")


def test_signup_waits_for_the_first_admin(tmp_path):
    with make_client(tmp_path, MemoryAccounts()) as c:
        r = signup(c)
        assert (r.status_code, code(r)) == (409, "conflict")


def test_signup_is_rate_limited_per_ip(tmp_path, accounts):
    with make_client(tmp_path, accounts, signups_per_ip_hour=1) as c:
        assert signup(c).status_code == 204
        c.cookies.clear()
        r = signup(c, "second@example.com")
        assert (r.status_code, code(r)) == (429, "rate_limited")


def test_forgot_mails_a_working_link_on_the_public_url(tmp_path, accounts):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer) as c:
        assert forgot(c, "ADA@example.com").status_code == 204
        wait_for(lambda: mailer.sent)
        to, link = mailer.sent[0]
        assert to == "ada@example.com"
        assert link.startswith("https://dev.example.com/invite/")
        path = link.removeprefix("https://dev.example.com")
        assert c.get(f"/api/v1{path.replace('/invite/', '/invites/')}").json()["kind"] == "reset"
        assert accept(c, path, password="new one", name=None).status_code == 204
        assert accept(c, path, password="again", name=None).status_code == 404  # one use
        c.cookies.clear()
        assert login(c, password="new one").status_code == 204


def test_forgot_says_the_same_for_an_unknown_email(tmp_path, accounts):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer) as c:
        assert forgot(c, "nobody@example.com").status_code == 204
        time.sleep(0.05)
        assert mailer.sent == []


def test_forgot_limits_mails_per_address_and_survives_a_failing_mailer(tmp_path, accounts):
    class Broken(FakeMailer):
        async def send_reset(self, to, link):
            await super().send_reset(to, link)
            raise OSError("ses down")

    mailer = Broken()
    with make_client(tmp_path, accounts, mailer, resets_per_email_hour=2) as c:
        for _ in range(4):
            assert forgot(c, "ada@example.com").status_code == 204
        time.sleep(0.1)
        assert len(mailer.sent) == 2


def test_forgot_retries_once_when_a_pooled_db_connection_died(tmp_path, accounts):
    """4 Nov 2026 on dev: by_email hit a dead pooled connection and the reset mail was lost."""
    from asyncpg.exceptions import ConnectionDoesNotExistError

    real, calls = accounts.by_email, []

    async def flaky(email):
        calls.append(email)
        if len(calls) == 1:
            raise ConnectionDoesNotExistError("connection was closed in the middle of operation")
        return await real(email)

    accounts.by_email = flaky
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer) as c:
        assert forgot(c, "ada@example.com").status_code == 204
        wait_for(lambda: mailer.sent)
    assert len(calls) == 2
    assert mailer.sent[0][0] == "ada@example.com"


# ---- email verification ---------------------------------------------------------------------------------------------


def verify(c, link_or_token):
    token = link_or_token.rsplit("/verify/", 1)[-1]
    return c.post("/api/v1/session/verify", json={"token": token}, headers=H)


def test_signup_mails_a_verify_link_and_the_app_waits_for_it(tmp_path, accounts):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer) as c:
        assert signup(c, "New@Example.com").status_code == 204
        wait_for(lambda: mailer.sent)
        to, link = mailer.sent[0]
        assert to == "new@example.com"
        assert link.startswith("https://dev.example.com/verify/")
        # signed in, but the app is locked until the link is opened
        s = c.get("/api/v1/session").json()
        assert (s["authenticated"], s["user"]["email_verified"]) == (True, False)
        r = c.get("/api/v1/concepts")
        assert (r.status_code, code(r)) == (403, "email_unverified")
        # the link works without a session (another browser or the phone), twice, and does not log in
        with make_client(tmp_path, accounts) as phone:
            assert verify(phone, link).status_code == 204
            assert verify(phone, link).status_code == 204
            assert phone.get("/api/v1/session").json()["authenticated"] is False
        s = c.get("/api/v1/session").json()  # the waiting browser goes on at once (no 30 s cache wait)
        assert s["user"]["email_verified"] is True
        assert c.get("/api/v1/concepts").status_code == 200


def test_verify_refuses_a_bad_or_foreign_token(tmp_path, accounts, client):
    r = verify(client, "nonsense")
    assert (r.status_code, code(r)) == (404, "not_found")
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer, session_secret="another secret") as other:
        assert signup(other).status_code == 204
        wait_for(lambda: mailer.sent)
    r = verify(client, mailer.sent[0][1])  # signed with another stack's secret
    assert (r.status_code, code(r)) == (404, "not_found")


def test_verify_link_expires(tmp_path, accounts, monkeypatch):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer) as c:
        assert signup(c).status_code == 204
        wait_for(lambda: mailer.sent)
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + acc.VERIFY_TTL.total_seconds() + 60)
        r = verify(c, mailer.sent[0][1])
        assert (r.status_code, code(r)) == (404, "not_found")


def test_resend_is_rate_limited_and_quiet_once_verified(tmp_path, accounts):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer, verify_mails_per_hour=2) as c:
        resend = lambda: c.post("/api/v1/session/verify/resend", headers=H)  # noqa: E731
        assert resend().status_code == 401  # needs a session
        assert signup(c).status_code == 204
        wait_for(lambda: len(mailer.sent) == 1)
        assert resend().status_code == 204
        wait_for(lambda: len(mailer.sent) == 2)
        r = resend()  # the sign-up mail counted too
        assert (r.status_code, code(r)) == (429, "rate_limited")
        assert verify(c, mailer.sent[1][1]).status_code == 204
        assert resend().status_code == 204
        time.sleep(0.05)
        assert len(mailer.sent) == 2


def test_signup_mail_failure_leaves_the_account_able_to_resend(tmp_path, accounts):
    class Broken(FakeMailer):
        async def send_verify(self, to, link):
            raise OSError("ses down")

    with make_client(tmp_path, accounts, Broken()) as c:
        assert signup(c).status_code == 204
        time.sleep(0.05)
        assert c.get("/api/v1/session").json()["user"]["email_verified"] is False
        assert c.post("/api/v1/session/verify/resend", headers=H).status_code == 204


def test_verification_off_and_other_ways_in_count_as_verified(tmp_path, accounts):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer, email_verification=False) as c:
        assert signup(c).status_code == 204
        assert c.get("/api/v1/session").json()["user"]["email_verified"] is True
        assert c.get("/api/v1/concepts").status_code == 200
    time.sleep(0.05)
    assert mailer.sent == []
    with make_client(tmp_path, accounts) as c:  # an invite
        login(c)
        inv = invite(c, "bob@example.com")
        c.cookies.clear()
        assert accept(c, inv["path"]).status_code == 204
        assert c.get("/api/v1/session").json()["user"]["email_verified"] is True


def test_reset_link_verifies_and_admin_can_mark_by_hand(tmp_path, accounts):
    mailer = FakeMailer()
    with make_client(tmp_path, accounts, mailer) as c:
        assert signup(c, "carl@example.com").status_code == 204
        wait_for(lambda: mailer.sent)
        mailer.sent.clear()
        c.cookies.clear()
        assert forgot(c, "carl@example.com").status_code == 204
        wait_for(lambda: mailer.sent)
        path = mailer.sent[0][1].removeprefix("https://dev.example.com")
        assert accept(c, path, password="new one", name=None).status_code == 204
        assert c.get("/api/v1/session").json()["user"]["email_verified"] is True

    with make_client(tmp_path, accounts) as c:
        assert signup(c, "dora@example.com").status_code == 204
        dora = c.get("/api/v1/session").json()["user"]["id"]
        c.cookies.clear()
        login(c)
        assert c.patch(f"/api/v1/users/{dora}", json={"email_verified": True}, headers=H).json()["email_verified"]
        users = {u["email"]: u for u in c.get("/api/v1/users").json()["users"]}
        assert users["dora@example.com"]["email_verified"] is True
        assert users["ada@example.com"]["email_verified"] is True
