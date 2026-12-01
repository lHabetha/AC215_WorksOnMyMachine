"""POST /api/v1/assessor/properties/{id}/ai-check on the synthetic release, with a fake Claude client."""

import asyncio
import io
import json

import fakeredis
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from earthgrep.assessor import synthetic
from earthgrep_api import assessor_release as arel
from earthgrep_api.app import create_app
from earthgrep_api.assessor_check import AiChecker, ViewPair, draw_outline, to_result
from earthgrep_api.assessor_llm import ClaudeAreaReader
from earthgrep_api.assessor_reviews import MemoryReviews
from earthgrep_api.settings import ApiSettings

from .conftest import seeded_accounts
from .test_assessor_api import A, FakeMessages, H, client_of, err, login, reply

POOL = {
    "verdict": "change",
    "summary": "A new in-ground pool behind the house.",
    "changes": [{"kind": "pool", "what": "in-ground pool behind the house", "sure": True, "view": 0}],
}


def make_app(tmp_path, folder, checker):
    settings = ApiSettings(_env_file=None, session_secret="t", frontend_dist=tmp_path / "dist", assessor_dir=folder)
    release = arel.AssessorRelease(arel.LocalSource(folder), tmp_path / "cache")
    return create_app(
        settings, redis=fakeredis.FakeAsyncRedis(), enqueue=lambda _: None, accounts=seeded_accounts(),
        assessor_release=release, assessor_reviews=MemoryReviews(), assessor_claude=ClaudeAreaReader(clients=[]),
        assessor_checker=checker,
    )  # fmt: skip


@pytest.fixture
def folder(tmp_path):
    return synthetic.build(tmp_path / "release")


def run(tmp_path, folder, checker):
    app = make_app(tmp_path, folder, checker)
    c = TestClient(app, base_url="https://testserver")
    c.__enter__()
    login(c)
    assert app.state.v1.state.assessor.release.wait(10)
    return c


def with_photos(c):
    """A property with photos (the endpoint works for any; the app offers it where nothing has checked)."""
    for pid in (f"P_{i}" for i in range(1, 11)):
        r = c.get(f"{A}/properties/{pid}")
        if r.status_code == 200 and r.json()["views"]:
            return pid
    raise AssertionError("no property with photos in the synthetic release")


def test_ai_check_answers_caches_and_shows_on_the_property(tmp_path, folder):
    fake = FakeMessages(answer=reply(POOL))
    c = run(tmp_path, folder, AiChecker(client=client_of(fake)))
    pid = with_photos(c)
    assert c.get(f"{A}/properties/{pid}").json()["ai_check"] is None
    r = c.post(f"{A}/properties/{pid}/ai-check", headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verdict"] == "change"
    assert body["changes"][0]["kind"] == "pool"
    assert body["changes"][0]["label"]
    assert body["views"] >= 1
    # both years of each view went in as images, the rules as the system prompt, and a JSON schema
    params = fake.calls[0]
    images = [b for b in params["messages"][0]["content"] if b["type"] == "image"]
    assert len(images) == 2 * body["views"]
    assert "yellow" in params["system"]
    assert params["output_config"]["format"]["type"] == "json_schema"
    # asked again: the cached answer, no second call; the property shows it
    assert c.post(f"{A}/properties/{pid}/ai-check", headers=H).json() == body
    assert len(fake.calls) == 1
    assert c.get(f"{A}/properties/{pid}").json()["ai_check"]["summary"] == POOL["summary"]


def test_ai_check_errors(tmp_path, folder):
    c = run(tmp_path, folder, AiChecker(client=None))  # no key: off
    pid = with_photos(c)
    err(c.post(f"{A}/properties/{pid}/ai-check", headers=H), 503, "ai_unavailable")
    err(c.post(f"{A}/properties/NOPE/ai-check", headers=H), 404, "not_found")
    err(c.post(f"{A}/properties/{pid}/ai-check"), 422, "validation_error")  # no client header


def test_ai_check_without_photos(tmp_path, folder):
    fake = FakeMessages(answer=reply(POOL))
    c = run(tmp_path, folder, AiChecker(client=client_of(fake)))
    err(c.post(f"{A}/properties/P_4/ai-check", headers=H), 404, "not_found")  # P_4 has no photos
    assert fake.calls == []


def test_ai_check_bad_answer_and_rate_limit(tmp_path, folder):
    fake = FakeMessages(answer=reply("not json"))
    c = run(tmp_path, folder, AiChecker(client=client_of(fake), per_user_hour=1))
    pid = with_photos(c)
    err(c.post(f"{A}/properties/{pid}/ai-check", headers=H), 502, "ai_bad_answer")
    err(c.post(f"{A}/properties/{pid}/ai-check", headers=H), 429, "rate_limited")


def test_ai_check_looks_at_every_view():
    """A large lot has up to 8 views: skipping some would make "No visible change" a claim about photos nobody saw."""
    fake = FakeMessages(answer=reply({"verdict": "none", "summary": "No visible change.", "changes": []}))
    pairs = [ViewPair(v, b"before", b"after") for v in range(8)]
    r = asyncio.run(AiChecker(client=client_of(fake)).check("r", "P_1", pairs, 2023, 2025, "u"))
    assert r.views == 8
    content = fake.calls[0]["messages"][0]["content"]
    assert sum(b["type"] == "image" for b in content) == 16
    assert fake.calls[0]["max_tokens"] >= 8000  # Opus always thinks, and thinking counts toward max_tokens


def test_outline_pixels_become_picture_fractions_and_a_size():
    buf = io.BytesIO()
    Image.new("RGB", (2048, 2048)).save(buf, "JPEG")  # Claude gets it at 1024 px, and answers in those pixels
    pair = ViewPair(3, buf.getvalue(), buf.getvalue(), [], (200.0, 100.0))
    square = [[256, 256], [512, 256], [512, 512], [256, 512]]
    change = {"kind": "pool", "what": "pool", "sure": True, "certainty": 90, "view": 3, "outline": square}
    off = {**change, "outline": [[0, 0], [5000, 0], [5000, 5000]]}
    r = to_result({"verdict": "change", "summary": "A pool.", "changes": [change, off]}, "m", 1, [pair])
    assert r.changes[0].shape == [[0.25, 0.25], [0.5, 0.25], [0.5, 0.5], [0.25, 0.5]]
    assert r.changes[0].area_sqft in (1240, 1250)  # 50 x 25 ft, rounded to 10
    assert r.changes[0].certainty == 90
    assert r.changes[1].shape is None
    assert r.changes[1].area_sqft is None


def test_to_result_keeps_only_known_values():
    r = to_result({"verdict": "change", "summary": "", "changes": [{"kind": "spaceship", "what": "x", "sure": True}]},
                  "m", 1)  # fmt: skip
    assert r.changes == []
    assert r.verdict == "unclear"
    r = to_result({"verdict": "none", "summary": "", "changes": []}, "m", 1)
    assert r.summary == "No visible change."
    assert to_result({"verdict": "maybe"}, "m", 1).verdict == "unclear"


def test_draw_outline_keeps_a_jpeg_and_shrinks_it():
    buf = io.BytesIO()
    Image.new("RGB", (2000, 1000), (40, 80, 40)).save(buf, "JPEG")
    out = draw_outline(buf.getvalue(), [[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]])
    im = Image.open(io.BytesIO(out))
    assert im.format == "JPEG"
    assert max(im.size) == 1024
    px = im.getpixel((int(0.2 * im.size[0]), int(0.5 * im.size[1])))
    assert isinstance(px, tuple)
    r, g, b = px[:3]
    assert r > 200
    assert g > 180
    assert b < 80
    assert json.dumps(POOL)  # fixture stays JSON
