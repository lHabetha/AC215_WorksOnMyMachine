import uuid

import fakeredis
import httpx
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from earthgrep import jobs as store
from earthgrep_api.app import create_app
from earthgrep_api.settings import ApiSettings

from .conftest import PASSWORD, seeded_accounts

H = {"X-Earthgrep-Client": "web/1"}
HASH = PasswordHasher().hash("shared setup pw")


def search_transport(state: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        if state["search"] == "up":
            return httpx.Response(200, json={"status": "ok", "layer": "l40-2024", "build_id": "b1", "loaded": True})
        if state["search"] == "loading":
            return httpx.Response(503, json={"status": "degraded", "search": "loading"})
        raise httpx.ConnectError("down")

    return httpx.MockTransport(handler)


@pytest.fixture
def env(tmp_path, accounts):
    state = {"search": "up", "enqueued": []}
    settings = ApiSettings(
        _env_file=None,
        app_password_hash=HASH,
        session_secret="test-secret",
        frontend_dist=tmp_path / "dist",
        jobs_per_user_hour=3,
    )
    redis = fakeredis.FakeAsyncRedis()

    async def enqueue(job_id):
        state["enqueued"].append(job_id)

    http = httpx.AsyncClient(transport=search_transport(state))
    app = create_app(settings, redis=redis, enqueue=enqueue, http=http, accounts=accounts)
    with TestClient(app, base_url="https://testserver") as client:
        yield client, state, settings


def login(client, password=PASSWORD, email="ada@example.com"):
    return client.post("/api/v1/session", json={"email": email, "password": password}, headers=H)


def new_job(client, text="golf courses in Massachusetts", cmid=None):
    body = {"text": text, "conversation_id": str(uuid.uuid4()), "client_msg_id": cmid or str(uuid.uuid4())}
    return client.post("/api/v1/jobs", json=body, headers=H)


def assert_error(r, status, code):
    assert r.status_code == status, r.text
    assert r.headers["content-type"].startswith("application/json")
    err = r.json()["error"]
    assert err["code"] == code
    assert set(err) == {"code", "message", "retry_after_s", "details"}
    return err


# ---- session --------------------------------------------------------------------------------------------------------


def test_session_flow(env):
    client, _, _ = env
    assert client.get("/api/v1/session").json() == {
        "authenticated": False,
        "expires_at": None,
        "user": None,
        "setup_required": False,
        "features": None,
    }
    assert_error(login(client, "wrong"), 401, "invalid_password")
    assert_error(login(client, email="nobody@example.com"), 401, "invalid_password")
    assert_error(client.post("/api/v1/session", json={"password": PASSWORD}, headers=H), 401, "invalid_password")
    assert login(client, email="ADA@Example.com").status_code == 204  # emails are matched lower-case
    client.cookies.clear()
    r = login(client)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"]
    for part in ("eg_session=", "HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=604800"):
        assert part.lower() in cookie.lower()
    s = client.get("/api/v1/session").json()
    assert s["authenticated"] is True
    assert s["expires_at"].endswith("Z")
    assert s["user"]["email"] == "ada@example.com"
    assert s["user"]["role"] == "admin"
    assert s["user"]["last_login_at"]
    assert "password_hash" not in s["user"]
    assert s["features"] == {
        "harness": "ms2", "show_cost": True, "process_detail": "full", "thinking_display": "summarized",
        "polygons": False, "lr": True,
    }  # fmt: skip
    assert client.delete("/api/v1/session", headers=H).status_code == 204
    assert client.get("/api/v1/session").json()["authenticated"] is False


def test_session_needs_client_header_and_valid_body(env):
    client, _, _ = env
    assert_error(client.post("/api/v1/session", json={"password": "x"}), 422, "validation_error")
    err = assert_error(
        client.post("/api/v1/session", json={"password": "x", "user": "y"}, headers=H), 422, "validation_error"
    )
    assert err["details"]["fields"]


def test_no_database_means_nobody_gets_in(tmp_path):
    settings = ApiSettings(_env_file=None, app_password_hash=HASH, frontend_dist=tmp_path)
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None)
    with TestClient(app, base_url="https://testserver") as client:
        assert_error(login(client, ""), 422, "validation_error")
        assert_error(login(client), 503, "accounts_unavailable")
        assert client.get("/api/v1/session").json()["setup_required"] is False


def test_forged_cookie_is_rejected(env):
    client, _, _ = env
    client.cookies.set("eg_session", "not-a-signed-token", domain="testserver")
    assert client.get("/api/v1/session").json()["authenticated"] is False
    assert_error(client.get("/api/v1/regions"), 401, "unauthenticated")


def test_login_rate_limit_per_ip(env):
    client, _, settings = env
    for _ in range(settings.login_attempts):
        assert login(client, "wrong").status_code == 401
    err = assert_error(login(client), 429, "rate_limited")  # even the right password waits
    assert 0 < err["retry_after_s"] <= settings.login_window_s
    other_ip = client.post(
        "/api/v1/session",
        json={"email": "ada@example.com", "password": PASSWORD},
        headers=H | {"CF-Connecting-IP": "9.9.9.9"},
    )
    assert other_ip.status_code == 204


# ---- auth on everything else ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/concepts", "/api/v1/regions", "/api/v1/jobs/abc", "/api/v1/chips/abc"])
def test_endpoints_need_session(env, path):
    client, _, _ = env
    assert_error(client.get(path), 401, "unauthenticated")


def test_health_without_cookie(env):
    client, _state, _ = env
    h = client.get("/api/v1/health").json()
    assert h["status"] == "ok"
    assert h["search"] == "up"
    assert h["build_id"] == "b1"
    assert h["layer"] == "l40-2024"
    assert client.get("/health").json()["status"] == "ok"  # compose healthcheck


def test_reference_data(env):
    client, _, _ = env
    login(client)
    regions = client.get("/api/v1/regions").json()["regions"]
    ma = next(r for r in regions if r["id"] == "US-MA")
    assert ma["name"] == "Massachusetts"
    assert len(ma["bbox"]) == 4
    assert len(regions) == 49
    concepts = client.get("/api/v1/concepts").json()
    assert concepts["concepts"] == []
    assert "golf courses in Massachusetts" in concepts["example_prompts"]


# ---- jobs -----------------------------------------------------------------------------------------------------------


def test_create_and_read_job(env):
    client, state, _ = env
    login(client)
    r = new_job(client)
    assert r.status_code == 202
    job = r.json()
    assert job["status"] == "queued"
    assert state["enqueued"] == [job["job_id"]]
    g = client.get(f"/api/v1/jobs/{job['job_id']}").json()
    assert g["status"] == "queued"
    assert g["last_seq"] == 1
    assert g["text"] == "golf courses in Massachusetts"
    assert g["events"][0]["type"] == "status"
    assert g["events"][0]["data"] == {"phase": "queued", "detail": None}
    assert "session_id" not in g
    assert "user_id" not in g
    meta = client.portal.call(store.get_meta, client.app.state.redis, job["job_id"])
    assert meta["user_id"] == "u-ada"  # for per-user cost in query_runs
    assert client.get(f"/api/v1/jobs/{job['job_id']}?after=1").json()["events"] == []
    assert_error(client.get(f"/api/v1/jobs/{job['job_id']}?after=-1"), 422, "validation_error")


def test_job_events_keep_unknown_fields(env):
    client, _, _ = env
    login(client)
    job_id = new_job(client).json()["job_id"]
    redis = client.app.state.redis
    feature = {
        "type": "Feature",
        "id": "s1",
        "geometry": {"type": "Point", "coordinates": [-71.2, 42.3]},
        "properties": {
            "site_id": "s1",
            "rank": 1,
            "similarity": 0.8,
            "region": "US-MA",
            "cell_count": 3,
            "area_m2": 4800,
            "verification": {"status": "confirmed", "confidence": 0.9, "reason": "fairways"},
            "details": {"chip_id": "c1", "nested": {"a": [1, 2]}},
            "future_field": True,
        },
    }
    results = {
        "result_id": "r1",
        "replaces": None,
        "sites": {"type": "FeatureCollection", "features": [feature]},
        "bbox": None,
    }
    client.portal.call(store.append_event, redis, job_id, "tool", {"name": "find_osm_places", "summary": "37", "ms": 5})
    client.portal.call(store.append_event, redis, job_id, "results", results)
    ev = client.get(f"/api/v1/jobs/{job_id}?after=1").json()["events"]
    assert [e["seq"] for e in ev] == [2, 3]
    assert ev[0]["data"] == {"name": "find_osm_places", "summary": "37", "ms": 5}
    props = ev[1]["data"]["sites"]["features"][0]["properties"]
    assert props["future_field"] is True
    assert props["details"]["nested"] == {"a": [1, 2]}


def test_idempotent_create(env):
    client, state, _ = env
    login(client)
    cmid = str(uuid.uuid4())
    a, b = new_job(client, cmid=cmid), new_job(client, cmid=cmid)
    assert (a.status_code, b.status_code) == (202, 200)
    assert a.json()["job_id"] == b.json()["job_id"]
    assert len(state["enqueued"]) == 1


def test_other_users_job_is_404(env, accounts):
    client, _, _ = env
    login(client)
    job_id = new_job(client).json()["job_id"]
    client.cookies.clear()
    assert login(client).status_code == 204  # the same user in a second browser sees it
    assert client.get(f"/api/v1/jobs/{job_id}").status_code == 200
    client.cookies.clear()
    pw = accounts.users["u-ada"].password_hash
    client.portal.call(
        lambda: accounts.create_user(email="bob@example.com", name="Bob", password_hash=pw, role="member")
    )
    assert login(client, email="bob@example.com").status_code == 204
    assert_error(client.get(f"/api/v1/jobs/{job_id}"), 404, "not_found")
    assert_error(client.get("/api/v1/jobs/does-not-exist"), 404, "not_found")


def test_job_validation(env):
    client, _, _ = env
    login(client)
    assert_error(new_job(client, text=""), 422, "validation_error")
    assert_error(new_job(client, text="x" * 501), 422, "validation_error")
    body = {"text": "a", "conversation_id": "not-a-uuid", "client_msg_id": str(uuid.uuid4())}
    assert_error(client.post("/api/v1/jobs", json=body, headers=H), 422, "validation_error")
    body = {
        "text": "a",
        "conversation_id": str(uuid.uuid4()),
        "client_msg_id": str(uuid.uuid4()),
        "options": {"k": 501},  # up to 500 since 1.3.0
    }
    assert_error(client.post("/api/v1/jobs", json=body, headers=H), 422, "validation_error")
    body["options"] = {"regions": ["US-MA"], "k": 20}
    assert client.post("/api/v1/jobs", json=body).status_code == 422  # no X-Earthgrep-Client header
    assert client.post("/api/v1/jobs", json=body, headers=H).status_code == 202


def test_job_rate_limit_per_user(env):
    client, _, settings = env
    login(client)
    for _ in range(settings.jobs_per_user_hour):
        assert new_job(client).status_code == 202
    err = assert_error(new_job(client), 429, "rate_limited")
    assert 0 < err["retry_after_s"] <= 3600
    client.cookies.clear()
    login(client)  # a new login is still the same user
    assert_error(new_job(client), 429, "rate_limited")


def test_job_rate_limit_per_day(env, tmp_path):
    settings = ApiSettings(_env_file=None, app_password_hash=HASH, frontend_dist=tmp_path, jobs_per_day=2)
    state = {"search": "up"}
    app = create_app(
        settings,
        redis=fakeredis.FakeAsyncRedis(),
        enqueue=lambda _: _noop(),
        http=httpx.AsyncClient(transport=search_transport(state)),
        accounts=seeded_accounts(),
    )
    with TestClient(app, base_url="https://testserver") as client:
        login(client)
        assert [new_job(client).status_code for _ in range(2)] == [202, 202]
        assert_error(new_job(client), 429, "rate_limited")


async def _noop():
    return None


@pytest.mark.parametrize("search", ["loading", "down"])
def test_search_unavailable(env, search):
    client, state, _ = env
    login(client)
    state["search"] = search
    client.app.state.v1.state.probe._at = 0  # drop the cached probe
    assert_error(new_job(client), 503, "search_unavailable")
    h = client.get("/api/v1/health").json()
    assert h["search"] == search
    assert h["status"] == "degraded"


def test_chips(env):
    client, _, _ = env
    login(client)
    client.portal.call(store.store_chip, client.app.state.redis, "c1", b"\x89PNG fake")
    r = client.get("/api/v1/chips/c1")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content == b"\x89PNG fake"
    client.portal.call(store.store_chip, client.app.state.redis, "c2", b"\xff\xd8\xff\xe0 fake")
    assert client.get("/api/v1/chips/c2").headers["content-type"] == "image/jpeg"
    assert_error(client.get("/api/v1/chips/nope"), 404, "not_found")


# ---- frontend -------------------------------------------------------------------------------------------------------


def test_placeholder_when_no_frontend_build(env):
    client, _, _ = env
    r = client.get("/app/anything")
    assert r.status_code == 200
    assert "<title>Earthgrep</title>" in r.text
    assert_error(client.get("/api/v1/nope"), 404, "not_found")
    assert_error(client.get("/api/v2/jobs"), 404, "not_found")


def test_serves_built_frontend_with_spa_fallback(env):
    client, _, settings = env
    dist = settings.frontend_dist
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    assert client.get("/").text == "<html>spa</html>"
    assert client.get("/app/c/123").text == "<html>spa</html>"
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/../pyproject.toml").text == "<html>spa</html>"


def test_openapi_matches_contract_paths():
    from pathlib import Path

    import yaml

    from earthgrep_api.openapi_check import generated_spec, missing

    contract = yaml.safe_load((Path(__file__).parents[3] / "docs/ms2/api/openapi.yaml").read_text())
    assert missing(contract, generated_spec()) == []


# ---- v2 stubs (contract P05): logged in only, 501 until P12 / P13 ---------------------------------------------------


def test_v2_chat_endpoints_are_stubs(env):
    client, _, _ = env
    cid, v1 = uuid.uuid4(), "/api/v1"
    calls = [
        ("GET", "/chats", None),
        ("GET", f"/chats/{cid}", None),
        ("PATCH", f"/chats/{cid}", {"title": "Golf"}),
        ("DELETE", f"/chats/{cid}", None),
        ("POST", "/jobs/abc/cancel", None),
        ("GET", f"/steps/{uuid.uuid4()}", None),
    ]
    for method, path, body in calls:
        assert_error(client.request(method, v1 + path, json=body, headers=H), 401, "unauthenticated")
    login(client)
    for method, path, body in calls:
        assert_error(client.request(method, v1 + path, json=body, headers=H), 501, "not_implemented")
    r = client.patch(f"{v1}/chats/{cid}", json={"title": ""}, headers=H)
    assert r.status_code == 422


def test_session_features_follow_agent_env(tmp_path, monkeypatch, accounts):
    for k, v in {"AGENT_HARNESS": "v2", "AGENT_SHOW_COST": "false", "AGENT_POLYGONS": "1"}.items():
        monkeypatch.setenv(k, v)
    settings = ApiSettings(_env_file=None, session_secret="s", frontend_dist=tmp_path)
    app = create_app(settings, redis=fakeredis.FakeAsyncRedis(), enqueue=None, accounts=accounts)
    with TestClient(app, base_url="https://testserver") as client:
        login(client)
        f = client.get("/api/v1/session").json()["features"]
    assert (f["harness"], f["show_cost"], f["polygons"], f["lr"]) == ("v2", False, True, True)
