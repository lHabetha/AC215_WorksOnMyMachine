"""Contracts P02 + P08: tool schemas, docs, interfaces and their fakes."""

import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from earthgrep import agent_schemas as a
from earthgrep import search_v2 as sv
from earthgrep.chats import ChatStore
from earthgrep_agents.backends import SearchError
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2 import api, schemas
from earthgrep_agents.v2.fakes import FakeChecker, FakeMeter, FakeSearch, ListSink, make_context
from earthgrep_agents.v2.search_client import HttpSearchV2

DOCS = Path(api.__file__).parent / "docs"
BUDGET = a.Budget(usd_left=2, s_left=1200, refine_rounds_left=3)


def test_every_tool_has_models_and_a_draft_doc() -> None:
    assert set(schemas.TOOLS) == {
        "set_scope",
        "set_polygon",
        "find_examples",
        "search",
        "check",
        "look",
        "show",
        "find_feedback",
        "make_file",
        "massgis_look",
        "parcel_info",
    }
    for name, (inp, out) in schemas.TOOLS.items():
        json.dumps(inp.model_json_schema())  # usable as the tool's input_schema
        assert {"status", "next", "budget"} <= set(out.model_fields)
        assert "DRAFT" in (DOCS / f"{name}.md").read_text().splitlines()[0]


def test_set_scope_takes_kind_and_years_and_caps_potential() -> None:
    fields = schemas.SetScopeIn.model_json_schema()["properties"]
    assert {"kind", "year", "year_from", "direction"} <= set(fields)
    assert "change_over_time" not in fields
    card = a.ConceptCard(label="Golf course", features=["fairways", "greens"], look_alikes=["park"])
    ok: dict[str, object] = {
        "search_id": "new",
        "title": "Golf",
        "user_words": "golf in MA",
        "regions": ["Massachusetts"],
    }
    ok |= {"resolution_m": 40, "concept_card": card, "visible": True, "visible_reason": "large, distinct"}
    assert schemas.SetScopeIn.model_validate(ok).potential_results == 100
    for bad in ({"potential_results": 501}, {"search_id": "golf"}, {"kind": "past"}, {"resolution_m": 10}):
        with pytest.raises(ValidationError):
            schemas.SetScopeIn.model_validate(ok | bad)


def test_outputs_and_refs() -> None:
    out = schemas.SearchOut(status=a.ToolStatus.refused, next="Add examples first.", budget=BUDGET, search_id="s1")
    out.gate = a.Gate.G2
    assert out.model_dump(mode="json")["gate"] == "G2"
    with pytest.raises(ValidationError):
        schemas.ShowOut(status=a.ToolStatus.ok, budget=BUDGET, search_id="s1")  # ty: ignore[missing-argument]
    schemas.CheckIn(search_id="s1", target="places", places=["e3", "r2.15"])
    with pytest.raises(ValidationError):
        schemas.SearchIn(search_id="new", type=a.SearchType.initial)


async def test_fakes_implement_the_interfaces() -> None:
    ctx = await make_context()
    store: ChatStore = ctx.store
    search: sv.SearchV2 = ctx.search
    checker: api.Checker = ctx.checker
    meter: api.Meter = ctx.meter
    events: api.EventSink = ctx.events
    assert (await ctx.budget()).usd_left == 2.0
    s = await store.open_search(ctx.chat_id, "Golf courses")
    ctx.handles["s1"], ctx.search_id = s.id, s.id
    assert ctx.resolve("s1") == s.id

    res = await search.search(sv.SearchV2Request(vector=[0.1] * 64, regions=["US-MA"], k_sites=500, return_cells=True))
    assert len(res.sites) == 500
    assert all(1 <= len(x.cells or []) <= 10 for x in res.sites)
    assert res.stats.cells_scanned == 6_000_000
    poly = {"type": "Polygon", "coordinates": [[[-70.6, 41.5], [-69.9, 41.5], [-69.9, 42.1], [-70.6, 41.5]]]}
    info = await search.create_scope(sv.ScopeCreate(geometry=poly, name="Cape Cod"))
    assert info.regions == ["US-MA"]
    assert await search.get_scope(info.scope_id) == info
    lr = await search.lr(sv.LrRequest(anchor=[0.1] * 64, places=[sv.LabelledPlace(cell_ids=[1], y=1, weight=1)]))
    assert len(lr.direction) == 65
    assert len((await search.sample(sv.SampleRequest(n=50))).cells) == 50
    vc = await search.vector_cells(sv.VectorsCellsRequest(polygons=[{"id": "p1", "geometry": poly}]))
    assert len(vc["items"][0]["cells"]) == 20

    seen: list[api.CheckVerdict] = []

    async def on_verdict(v: api.CheckVerdict) -> None:
        seen.append(v)

    card = a.ConceptCard(label="Golf course", features=["greens"])
    items = [api.CheckItem(place_id=a.new_id(), lon=-71 + 0.01 * i, lat=42) for i in range(30)]
    verdicts = await checker.check(ctx.call(a.LlmPurpose.check), api.CheckRequest(card=card, items=items), on_verdict)
    assert seen == verdicts
    assert len({v.label for v in verdicts}) > 2

    await meter.create(ctx.call(a.LlmPurpose.agent), model="x")
    async with meter.stream(ctx.call(a.LlmPurpose.agent), model="x"):
        pass
    assert await meter.message_usd(ctx.message_id) == pytest.approx(0.02)
    assert (await ctx.budget()).usd_left == pytest.approx(1.98)
    assert {c.purpose for c in ctx.meter.calls} == {a.LlmPurpose.agent}

    await events.emit(a.EventType.thinking, a.ThinkingDelta(block=0, delta="Looking"))
    assert isinstance(ctx.events, ListSink)
    assert ctx.events.of(a.EventType.thinking)[0].model_dump()["delta"] == "Looking"


def test_fake_checker_failures_are_unchecked() -> None:
    assert FakeChecker(fail_every=1).fail_every == 1
    assert FakeMeter().usd_per_call > 0
    assert FakeSearch().scopes == {}


async def test_http_search_client() -> None:
    sent: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(404, json={"detail": "no such scope"})
        sent.append(json.loads(req.content))
        return httpx.Response(501, json={"detail": "not built yet"})

    c = HttpSearchV2("http://search", "tok")
    c.client = httpx.AsyncClient(base_url="http://search", transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError) as e:
        await c.search(sv.SearchV2Request(vector=[0.1] * 64, scan_rule=sv.ScanRule.base))
    assert e.value.status == 501
    assert sent[0]["layer"] == "l40-2025"  # v2 always searches 2025
    assert await c.get_scope("nope") is None
    await c.aclose()


def test_v2_settings_flags() -> None:
    s = AgentSettings(_env_file=None)
    assert s.agent_harness == "ms2"  # v2 only where AGENT_HARNESS=v2
    assert (s.thinking_display, s.process_detail, s.show_cost) == ("summarized", "full", True)
    assert (s.message_wall_s, s.wrap_up_s, s.message_budget_usd) == (1200, 1080, 2.0)
    assert s.polygon_enabled is False


async def test_http_search_lr_timeout_matches_the_server_deadline() -> None:
    """The box answers /v1/lr within LR_DEADLINE_S; the client waits a little longer, then reports a SearchError."""
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.extensions.get("timeout", {}))
        raise httpx.ReadTimeout("slow", request=req)

    assert AgentSettings(_env_file=None).lr_timeout_s == a.LR_CLIENT_TIMEOUT_S > a.LR_DEADLINE_S
    c = HttpSearchV2("http://search", "tok", lr_timeout_s=a.LR_CLIENT_TIMEOUT_S)
    c.client = httpx.AsyncClient(base_url="http://search", transport=httpx.MockTransport(handler))
    req = sv.LrRequest(anchor=[0.1] * 64, places=[sv.LabelledPlace(cell_ids=[1], y=1, weight=1.0)])
    with pytest.raises(SearchError, match="within 50"):
        await c.lr(req)
    assert seen[0]["read"] == a.LR_CLIENT_TIMEOUT_S
    await c.aclose()


async def test_http_search_retries_a_busy_503_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 503 with Retry-After (the older-year cache is pinned) is retried once; one without it is not."""
    import earthgrep_agents.v2.search_client as sc

    waits: list[float] = []

    async def no_sleep(s: float) -> None:
        waits.append(s)

    monkeypatch.setattr(sc.asyncio, "sleep", no_sleep)
    answers = [httpx.Response(503, headers={"Retry-After": "300"}, json={"detail": "busy"}), httpx.Response(501)]

    def handler(req: httpx.Request) -> httpx.Response:
        return answers.pop(0) if answers else httpx.Response(503, json={"detail": "index loading"})

    c = HttpSearchV2("http://search", "tok")
    c.client = httpx.AsyncClient(base_url="http://search", transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError) as e:
        await c.search(sv.SearchV2Request(vector=[0.1] * 64))
    assert e.value.status == 501
    assert waits == [sc.RETRY_AFTER_MAX_S]
    with pytest.raises(SearchError) as e:
        await c.search(sv.SearchV2Request(vector=[0.1] * 64))
    assert e.value.status == 503
    assert len(waits) == 1  # no Retry-After: no retry
    await c.aclose()
