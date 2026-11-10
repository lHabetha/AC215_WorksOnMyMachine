"""E5 (evals/change_rank.py): the two /v1/change requests rebuilt from a stored change round, and the table."""

from earthgrep.agent_schemas import SearchType
from earthgrep_agents.v2.evals.change_rank import round_requests, site_item, table
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import SearchIn
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search


async def test_round_requests_repeat_the_round_once_per_ranking() -> None:
    ctx = await make_context()
    s = await seed_search(ctx, time_kind="change", year_from=2018, year=2025, direction="gained")
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    (sent,) = [c[1] for c in ctx.search.calls if c[0] == "change"]  # type: ignore[attr-defined]
    (rnd,) = await ctx.store.list_rounds(s.id)
    scope = await ctx.store.get_scope(rnd.scope_id)
    assert scope is not None
    reqs = await round_requests(ctx, s, scope, rnd, 20)
    assert [r.rank for r in reqs] == ["change", "thing"]
    for r in reqs:
        assert r.vector == sent.vector
        assert (r.layer_from, r.layer_to, r.direction) == (sent.layer_from, sent.layer_to, sent.direction)
        assert (r.line_from, r.line_to, r.regions) == (sent.line_from, sent.line_to, sent.regions)
        assert r.k_sites == 20
    resp = await ctx.search.change(reqs[0])
    a, b = site_item(resp.sites[0]), site_item(resp.sites[0])
    assert a.place_id == b.place_id  # one check per site, shared by both rankings


def test_table_sums_both_rankings() -> None:
    row = {"search": "s4", "title": "Solar", "years": "2018->2023", "overlap": 7}
    out = {
        "top": 20, "usd": 0.08, "calls": 33,
        "rounds": [row | {"change": {"yes": 9, "sites": 20, "yes_top10": 5}, "thing": {"yes": 14, "sites": 20,
                                                                                         "yes_top10": 8}}],
    }  # fmt: skip
    text = table(out)
    assert "total yes: change 9, thing 14" in text
    assert "s4 Solar" in text
