"""The set_scope tool (P30): whole regions, can't-answer cases, polygons needed, ambiguity, year, security slot."""

import pytest

from earthgrep.agent_schemas import CantAnswerReason, ConceptCard, EventType, Resolution, ToolStatus, search_line
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.fakes import ListSink, make_context
from earthgrep_agents.v2.schemas import SetScopeIn, SetScopeOut
from earthgrep_agents.v2.tools.set_scope import SetScopeTool, other_year, scope_label

CARD = ConceptCard(label="Golf course", features=["fairways", "greens"], look_alikes=["park"])


def _in(regions: list[str], **kw: object) -> SetScopeIn:
    base: dict[str, object] = {
        "search_id": "new", "title": "Golf courses", "user_words": "golf courses", "regions": regions,
        "resolution_m": Resolution.m40, "concept_card": CARD, "visible": True, "visible_reason": "large green areas",
    }  # fmt: skip
    return SetScopeIn.model_validate(base | kw)


async def _run(regions: list[str], polygons: bool = True, **kw: object) -> tuple[SetScopeOut, object, object]:
    settings = AgentSettings(_env_file=None, AGENT_POLYGONS=polygons)  # type: ignore[call-arg]
    ctx = await make_context(settings=settings)
    res = await SetScopeTool().run(ctx, _in(regions, **kw))
    assert isinstance(res.output, SetScopeOut)
    return res.output, res, ctx


async def test_one_state_opens_a_search_with_a_scope() -> None:
    out, res, ctx = await _run(["Massachusetts"], expected_results=40)
    assert out.status is ToolStatus.ok
    assert out.search_possible is True
    assert out.search_id == "s1"
    assert out.regions == ["US-MA"]
    assert out.scope_line == "Massachusetts · 2025 · 40 m"
    assert out.cells == pytest.approx(13.4e6, rel=0.02)
    assert out.scan_cells == 6_000_000
    assert out.coverage == 1.0
    assert out.expected_results == 40
    assert out.potential_results == 100
    assert out.security.flags == []
    assert out.security.action == "none"
    assert not res.reply_now  # type: ignore[attr-defined]
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    assert s.search_possible
    assert s.resolution_m is Resolution.m40
    scope = await ctx.store.get_scope(s.scope_id)
    assert scope.kind == "regions"
    assert scope.year == 2025
    assert isinstance(ctx.events, ListSink)  # type: ignore[attr-defined]
    assert len(ctx.events.of(EventType.scope)) == 1  # type: ignore[attr-defined]


async def test_groups_countries_and_the_whole_index() -> None:
    out, _, _ = await _run(["New England", "Quebec"], resolution_m=Resolution.m320)
    assert out.regions == ["CA-QB", "US-CT", "US-MA", "US-ME", "US-NH", "US-RI", "US-VT"]
    # Quebec is in the cold tier (S3 only, docs/hot-cold-tiers.md): slower, and the agent is told to say so
    assert out.scope_line == "New England and Quebec · 2025 · 320 m · slower: outside the default area"
    assert any(w.startswith("Canada: outside the default area") for w in out.warnings)
    out, _, _ = await _run(["New England", "Bavaria"], resolution_m=Resolution.m320)
    assert out.scope_line == "New England and Bavaria · 2025 · 320 m"
    assert not any("default area" in w for w in out.warnings)
    out, _, _ = await _run(["everywhere"])
    assert out.regions == ["ALL"]
    assert out.cells == pytest.approx(27e9, rel=0.03)
    assert out.scan_cells == pytest.approx(0.006 * (out.cells or 0), rel=0.01)  # 0.6 % beats n above 1 B cells
    assert any("Africa" in w for w in out.warnings)


async def test_outside_coverage_is_not_possible_and_replies_now() -> None:
    out, res, ctx = await _run(["Kenya"])
    assert out.status is ToolStatus.not_possible
    assert out.search_possible is False
    assert out.reason_code is CantAnswerReason.outside_coverage
    assert "Kenya" in (out.reason or "")
    assert res.reply_now  # type: ignore[attr-defined]
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    assert s.search_possible is False
    assert s.reason_code is CantAnswerReason.outside_coverage


async def test_partly_outside_searches_the_covered_part() -> None:
    out, _, _ = await _run(["Kenya", "Brazil"])
    assert out.status is ToolStatus.ok
    assert out.regions == ["BR"]
    assert any("Kenya" in w for w in out.warnings)


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"kind": "older_year", "year": 2016}, CantAnswerReason.year_not_served),
        ({"kind": "change", "year_from": 2023, "year": 2019}, CantAnswerReason.year_not_served),
        ({"kind": "change"}, CantAnswerReason.year_not_served),
        ({"visible": False, "visible_reason": "indoor use cannot be seen"}, CantAnswerReason.not_visible),
    ],
)
async def test_cannot_answer_cases(kw: dict[str, object], code: CantAnswerReason) -> None:
    out, res, _ = await _run(["Massachusetts"], **kw)
    assert out.status is ToolStatus.not_possible
    assert out.reason_code is code
    assert res.reply_now  # type: ignore[attr-defined]


async def test_too_few_cells(monkeypatch: pytest.MonkeyPatch) -> None:
    from earthgrep_agents.v2.tools import set_scope

    monkeypatch.setattr(set_scope.aliases, "cell_estimate", lambda regions, res: 9)
    out, _, _ = await _run(["Rhode Island"])
    assert out.reason_code is CantAnswerReason.too_few_cells
    assert out.cells == 9


async def test_ambiguous_place_asks() -> None:
    out, res, _ = await _run(["Georgia"])
    assert out.status is ToolStatus.ambiguous_place
    assert out.search_possible is None
    assert any("United States" in c for c in out.candidates)
    assert res.reply_now  # type: ignore[attr-defined]


async def test_unknown_terms_need_a_polygon_or_are_not_supported() -> None:
    out, res, ctx = await _run(["Barnstable County"])
    assert out.status is ToolStatus.needs_polygon
    assert out.unresolved_terms == ["Barnstable County"]
    assert "set_polygon on s1" in out.next
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    assert s.resolution_m is Resolution.m40  # set_polygon builds on it
    assert s.scope_id is None
    assert not res.reply_now  # type: ignore[attr-defined]
    out, _, _ = await _run(["Barnstable County", "Rhode Island"], polygons=False)
    assert out.status is ToolStatus.not_supported
    assert out.regions == ["US-RI"]


async def test_a_named_year_on_a_newest_scope_warns() -> None:
    out, _, _ = await _run(["Texas"], user_words="solar farms in Texas in 2019")
    assert out.status is ToolStatus.ok
    assert any("2019" in w and "older_year" in w for w in out.warnings)


async def test_older_year_scope() -> None:
    out, res, ctx = await _run(["Texas"], user_words="solar farms in Texas in 2019", kind="older_year", year=2019)
    assert out.status is ToolStatus.ok
    assert (out.kind, out.year, out.year_from) == ("older_year", 2019, None)
    assert out.scope_line == "Texas · 2019 · 40 m"
    assert not out.warnings
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    scope = await ctx.store.get_scope(s.scope_id)
    assert (s.time_kind, s.year, scope.time_kind, scope.year) == ("older_year", 2019, "older_year", 2019)
    # 2025 named as an older year is the newest year
    out, _, _ = await _run(["Texas"], kind="older_year", year=2025)
    assert (out.kind, out.year) == ("newest", 2025)


async def test_change_scope() -> None:
    out, res, ctx = await _run(
        ["Maine"], user_words="forest lost in Maine since 2020", kind="change", year_from=2020, direction="lost",
        resolution_m=Resolution.m320,
    )  # fmt: skip
    assert out.status is ToolStatus.ok
    assert (out.kind, out.year_from, out.year, out.direction) == ("change", 2020, 2025, "lost")
    assert out.scope_line == "Maine · 2020 → 2025, lost · 40 m"
    assert any("40 m" in w for w in out.warnings)  # the change store is 40 m
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    scope = await ctx.store.get_scope(s.scope_id)
    assert (scope.time_kind, scope.year_from, scope.year, scope.direction) == ("change", 2020, 2025, "lost")
    assert int(scope.resolution_m) == 40
    assert "2020 → 2025" in search_line(s, scope.label)


async def test_changing_an_existing_search_keeps_its_handle() -> None:
    _, res, ctx = await _run(["Massachusetts"])
    res2 = await SetScopeTool().run(ctx, _in(["Rhode Island"], search_id="s1", potential_results=300))  # type: ignore[arg-type]
    out2 = res2.output
    assert isinstance(out2, SetScopeOut)
    assert out2.search_id == "s1"
    assert out2.regions == ["US-RI"]
    assert out2.potential_results == 300
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    assert s.potential_results == 300
    bad = await SetScopeTool().run(ctx, _in(["Rhode Island"], search_id="s9"))  # type: ignore[arg-type]
    assert bad.output.status is ToolStatus.error


def test_helpers() -> None:
    assert scope_label(["A"]) == "A"
    assert scope_label(["A", "B"]) == "A and B"
    assert scope_label(["A", "B", "C"]) == "A, B and C"
    assert scope_label(["A", "B", "C", "D"]) == "A, B and 2 more"
    assert other_year("golf courses in 2019") == 2019
    assert other_year("golf courses in 2025") is None
    assert other_year("route 2001 area") == 2001
    assert other_year("golf courses") is None


async def test_many_terms_and_big_groups_work() -> None:
    # live bug (dev, 30 Oct): the agent spelled out Europe and more; 69 terms failed the old 60-item limit
    from earthgrep_tools.states import COUNTRY_NAMES

    terms = (
        list(COUNTRY_NAMES.values())
        + ["Texas", "Bavaria", "Quebec"]
        + [f"US-{c}" for c in ["MA", "RI", "CT", "NH", "VT", "ME"]]
    )
    terms += ["Ontario", "Alberta", "Catalonia", "Lombardy", "Scotland", "Wales", "Norway", "Finland", "Wallonia"]
    terms += ["Andalusia", "Kenya", "Japan", "Peru", "Chile", "Texas", "Iowa", "Ohio"]
    assert len(terms) >= 69
    out, _, _ = await _run(terms)
    assert out.status is ToolStatus.ok
    assert out.regions == ["ALL"]  # every region named: one id for the search service
    assert any("Kenya" in w for w in out.warnings)
    out, _, _ = await _run(["US", "Europe"])
    assert out.status is ToolStatus.ok
    assert "US" in out.regions
    assert "DE" in out.regions
    assert len(out.regions) == 27  # US + 26 European countries; whole countries stay country codes


async def test_us_and_europe_scope_searches_end_to_end() -> None:
    from earthgrep.agent_schemas import SearchType
    from earthgrep_agents.v2.schemas import SearchIn
    from earthgrep_agents.v2.tools.search import SearchTool
    from earthgrep_agents.v2.tools.testing import seed_search

    ctx = await make_context()
    await seed_search(ctx)  # s1 with examples
    res = await SetScopeTool().run(ctx, _in(["US", "Europe"], search_id="s1", title="Wind farms"))
    assert res.output.status is ToolStatus.ok
    out = await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    assert out.output.status is ToolStatus.ok
    req = ctx.search.calls[-1][1]  # type: ignore[attr-defined]
    assert len(req.regions) == 27


async def test_whole_regions_carry_an_outline_for_the_map_only() -> None:
    _, res, ctx = await _run(["Benelux"])
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    scope = await ctx.store.get_scope(s.scope_id)
    assert scope.kind == "regions"
    assert scope.polygon["type"] in ("Polygon", "MultiPolygon")
    assert scope.search_scope_id is None  # never a mask
    (ev,) = ctx.events.of(EventType.scope)  # type: ignore[attr-defined]
    assert ev.scope.polygon == scope.polygon
    assert "polygon" not in res.output.model_dump()  # type: ignore[attr-defined]  # the model never reads it
    _, res, ctx = await _run(["everywhere"])
    s = await ctx.store.get_search(res.search_id)  # type: ignore[attr-defined]
    assert (await ctx.store.get_scope(s.scope_id)).polygon is None


async def test_a_failed_outline_does_not_fail_the_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from earthgrep_agents.v2.tools import set_scope

    def boom(regions: list[str]) -> None:
        raise OSError("no data file")

    monkeypatch.setattr(set_scope.region_outlines, "outline", boom)
    out, _, _ = await _run(["Texas"])
    assert out.status is ToolStatus.ok
