import gzip
import json
from pathlib import Path

import fakeredis
import httpx
import pytest

from earthgrep import jobs as store
from earthgrep_agents import trace as trace_mod
from earthgrep_agents.fakes import FakeSearch, FakeTools, ReplayLLM, ScriptedLLM, message
from earthgrep_agents.harness import Harness
from earthgrep_agents.settings import AgentSettings

FAKE_KEY = "sk-ant-api03-FAKEFAKEFAKEFAKEFAKE"


async def run(llm, tmp_path, tools=None, **kw):
    r = fakeredis.FakeAsyncRedis()
    await store.create_job(
        r, job_id="jt", session_id="s", conversation_id="c", client_msg_id="m", text="golf courses in Massachusetts"
    )
    s = AgentSettings(_env_file=None, trace_dir=tmp_path, **kw)
    h = Harness(
        "jt",
        await store.get_meta(r, "jt"),
        llm=llm,
        tools=tools or FakeTools(),
        search=FakeSearch(),
        redis=r,
        settings=s,
    )
    row = await h.run()
    return h, row


def read_trace(path) -> list[dict]:
    return [json.loads(line) for line in gzip.decompress(Path(path).read_bytes()).decode().splitlines()]


async def test_trace_file_has_header_steps_and_footer(tmp_path):
    h, row = await run(ScriptedLLM(), tmp_path)
    assert h.trace_uri.endswith("/jt.jsonl.gz")
    assert h.trace_uri.startswith(str(tmp_path))
    lines = read_trace(h.trace_uri)
    head = lines[0]
    assert head["type"] == "header"
    assert head["prompt_version"] == trace_mod.prompt_version()
    assert head["models"]["agent"] == "claude-sonnet-5-5"
    assert head["budgets"]["usd"] == 0.75
    assert head["text"] == "golf courses in Massachusetts"
    kinds = [line["type"] for line in lines]
    assert kinds[-1] == "footer"
    assert {"llm", "tool", "vision"} <= set(kinds)
    llm = next(line for line in lines if line["type"] == "llm")
    assert llm["request"]["new_messages"][0]["role"] == "user"
    assert llm["response"]["usage"]["input_tokens"] > 0
    assert llm["ms"] >= 0
    vision = next(line for line in lines if line["type"] == "vision")
    assert vision["chip_id"]
    assert "verdict" in vision["response"]
    assert lines[-1]["status"] == "done"
    # every event of the job is in the query_runs row, the first one written by the API
    assert row["events"][0]["data"]["phase"] == "queued"
    assert row["events"][-1]["data"]["phase"] == "done"
    t = h.agent_trace_row(row)
    assert t["trace_uri"] == h.trace_uri
    assert t["steps"] == h.steps
    assert t["tokens_in"] > 0
    assert t["tokens_out"] > 0


async def test_thinking_blocks_are_kept_as_returned(tmp_path):
    content = [
        {"type": "thinking", "thinking": "", "signature": "sig-abc"},
        {"type": "tool_use", "id": "f", "name": "finish", "input": {"sites": [], "summary": "nothing"}},
    ]
    llm = ReplayLLM([message(content, "tool_use", "claude-sonnet-5-5").model_dump()])
    h, _ = await run(llm, tmp_path)
    llm_line = next(line for line in read_trace(h.trace_uri) if line["type"] == "llm")
    assert llm_line["response"]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-abc"}


async def test_no_secrets_no_images_and_long_results_are_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SEARCH_INTERNAL_TOKEN", "internal-token-value-123")

    class Leaky(FakeTools):
        async def geocode(self, text):
            return {"name": f"{FAKE_KEY} internal-token-value-123 " + "x" * 30_000, "lon": -71.0, "lat": 42.3}

    turns = [
        [
            {"type": "tool_use", "id": "a", "name": "geocode", "input": {"text": "Boston"}},
            {
                "type": "tool_use",
                "id": "b",
                "name": "view_place",
                "input": {"place": {"name": "X", "lon": -71, "lat": 42}},
            },
        ],
        [{"type": "tool_use", "id": "c", "name": "finish", "input": {"sites": [], "summary": "done"}}],
    ]
    llm = ReplayLLM([message(t, "tool_use", "claude-sonnet-5-5").model_dump() for t in turns])
    h, _ = await run(llm, tmp_path, tools=Leaky())
    raw = gzip.decompress(Path(h.trace_uri).read_bytes()).decode()
    assert FAKE_KEY not in raw
    assert "internal-token-value-123" not in raw
    assert "<redacted>" in raw
    assert "iVBOR" not in raw  # no base64 PNG anywhere
    tools = [json.loads(line) for line in raw.splitlines() if json.loads(line)["type"] == "tool"]
    view = next(t for t in tools if t["name"] == "view_place")
    assert view["result"][1]["omitted"]
    geo = next(t for t in tools if t["name"] == "geocode")
    assert len(geo["result"]) < 21_000
    assert "[cut," in geo["result"]


async def test_gcs_upload_is_create_only(monkeypatch):
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "169.254.169.254":
            assert req.headers["Metadata-Flavor"] == "Google"
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3599})
        seen["url"], seen["auth"], seen["body"] = req.url, req.headers["Authorization"], req.content
        return httpx.Response(200, json={"name": "x"})

    real = httpx.AsyncClient
    monkeypatch.setattr(trace_mod.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    t = trace_mod.Trace("job9", {"x": 1})
    uri = await t.save("gs://earthgrep-dev-layers", Path("/nonexistent"))
    assert uri == f"gs://earthgrep-dev-layers/{t.object_name()}"
    assert t.object_name().startswith("traces/")
    assert seen["url"].params["ifGenerationMatch"] == "0"
    assert seen["url"].params["name"] == t.object_name()
    assert seen["auth"] == "Bearer tok"
    assert json.loads(gzip.decompress(seen["body"]).splitlines()[0])["type"] == "header"


async def test_failed_upload_does_not_fail_the_job(tmp_path, monkeypatch):
    async def boom(self, store, local_dir):
        raise RuntimeError("bucket says no")

    monkeypatch.setattr(trace_mod.Trace, "save", boom)
    h, row = await run(ScriptedLLM(), tmp_path)
    assert row["status"] == "done"
    assert h.trace_uri is None


@pytest.mark.parametrize("n", [0, 1])
def test_prompt_version_is_stable(n):
    assert trace_mod.prompt_version() == trace_mod.prompt_version()
    assert len(trace_mod.prompt_version()) == 12
