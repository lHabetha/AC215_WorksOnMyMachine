"""Polygon masks the search service lost (new build, wiped instance store): scans post the stored GeoJSON again."""

from datetime import UTC, datetime

import pytest
from shapely.geometry import box, mapping

from earthgrep.agent_schemas import Resolution, Scope, SearchType, ToolStatus, new_id
from earthgrep.search_v2 import LrRequest, ScopeCreate, SearchV2Request
from earthgrep_agents.backends import SearchError
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.fakes import FakeSearch, make_context
from earthgrep_agents.v2.schemas import SearchIn
from earthgrep_agents.v2.tools.common import ensure_search_scope, scan_in_scope
from earthgrep_agents.v2.tools.refine import refine_scan
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search

POLY = dict(mapping(box(-71.9, 42.16, -71.02, 42.74)))  # roughly Middlesex County, MA


async def _polygon_search(ctx: ToolContext) -> Scope:
    s = await seed_search(ctx)
    info = await ctx.search.create_scope(ScopeCreate(geometry=POLY, layer="l40-2025", name="Middlesex County, MA"))
    scope = Scope(
        id=new_id(), search_id=s.id, kind="polygon", label="Middlesex County, MA", regions=["US-MA"], polygon=POLY,
        search_scope_id=info.scope_id, resolution_m=Resolution.m40, cells=info.cells, coverage=1.0,
        search_possible=True, created_at=datetime.now(UTC),
    )  # fmt: skip
    await ctx.store.add_scope(scope)
    await ctx.store.update_search(s.id, scope_id=scope.id)
    return scope


def _fake(ctx: ToolContext) -> FakeSearch:
    assert isinstance(ctx.search, FakeSearch)
    return ctx.search


def _sent(ctx: ToolContext, kind: str) -> list[object]:
    return [req for k, req in _fake(ctx).calls if k == kind]


async def test_live_mask_is_used_as_is() -> None:
    ctx = await make_context()
    scope = await _polygon_search(ctx)
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert res.output.status is ToolStatus.ok
    (req,) = _sent(ctx, "search")
    assert isinstance(req, SearchV2Request)
    assert req.scope_id == scope.search_scope_id
    assert len(_sent(ctx, "create_scope")) == 1  # only the one made in the setup


async def test_lost_mask_is_posted_again_before_the_initial_scan() -> None:
    ctx = await make_context()
    scope = await _polygon_search(ctx)
    _fake(ctx).scopes.clear()  # the service forgot every mask
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert res.output.status is ToolStatus.ok
    posted = _sent(ctx, "create_scope")[-1]
    assert isinstance(posted, ScopeCreate)
    assert posted.geometry == POLY
    (req,) = _sent(ctx, "search")
    assert isinstance(req, SearchV2Request)
    assert req.scope_id != scope.search_scope_id
    assert req.scope_id in _fake(ctx).scopes


async def test_a_422_reposts_once_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = await make_context()
    await _polygon_search(ctx)
    fake = _fake(ctx)
    real = fake.search
    tries: list[str | None] = []

    async def stale_once(req: SearchV2Request) -> object:
        tries.append(req.scope_id)
        if len(tries) == 1:
            raise SearchError("search service answered 422: unknown scope_id", 422)
        return await real(req)

    monkeypatch.setattr(fake, "search", stale_once)
    res = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert res.output.status is ToolStatus.ok
    assert len(tries) == 2
    assert len(_sent(ctx, "create_scope")) == 2  # setup + the forced re-post


async def test_refine_scan_uses_the_live_mask() -> None:
    ctx = await make_context()
    scope = await _polygon_search(ctx)
    _fake(ctx).scopes.clear()
    res = await SearchTool({SearchType.refine: refine_scan}).run(ctx, SearchIn(search_id="s1", type=SearchType.refine))
    assert res.output.status is ToolStatus.ok
    (req,) = _sent(ctx, "lr")
    assert isinstance(req, LrRequest)
    assert req.scope_id in _fake(ctx).scopes
    assert req.scope_id != scope.search_scope_id


async def test_region_scopes_and_other_errors_are_untouched() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    region_scope = await ctx.store.get_scope(s.scope_id)  # type: ignore[arg-type]
    assert region_scope is not None
    assert await ensure_search_scope(ctx, region_scope) is None

    async def fails(scope_id: str | None) -> None:
        raise SearchError("search service answered 422", 422)

    with pytest.raises(SearchError):  # a region scope has no mask to post again
        await scan_in_scope(ctx, region_scope, fails)
    poly = await _polygon_search(ctx)

    async def boom(scope_id: str | None) -> None:
        raise SearchError("search service answered 500", 500)

    with pytest.raises(SearchError):
        await scan_in_scope(ctx, poly, boom)
