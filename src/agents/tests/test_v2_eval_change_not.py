"""E6 (evals/change_not.py): the round's /v1/change request without and with a was_not condition, and the table."""

from earthgrep.agent_schemas import SearchType
from earthgrep_agents.v2.evals.change_not import not_requests, table
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import SearchIn
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search


async def test_not_requests_add_one_max_condition_to_the_round_as_it_ran() -> None:
    ctx = await make_context()
    await seed_search(ctx, title="Farmland")  # s1
    forest = await seed_search(ctx, title="Forest")  # s2
    s = await seed_search(ctx, title="Solar", time_kind="change", year_from=2018, year=2025, direction="gained")
    await SearchTool().run(ctx, SearchIn(search_id="s3", type=SearchType.initial, was="s1"))
    (sent,) = [c[1] for c in ctx.search.calls if c[0] == "change"]  # type: ignore[attr-defined]
    (rnd,) = await ctx.store.list_rounds(s.id)
    scope = await ctx.store.get_scope(rnd.scope_id)
    assert scope is not None
    (as_ran, with_not), line = await not_requests(ctx, s, scope, rnd, forest, 20)
    assert as_ran.rank == sent.rank == "thing"  # gained: the agent's "auto" ranking
    assert as_ran.vector == with_not.vector == sent.vector
    assert len(as_ran.conditions) == 1
    assert as_ran.conditions[0].min is not None
    extra = with_not.conditions[-1]
    assert len(with_not.conditions) == 2
    assert (extra.layer, extra.max, extra.min) == ("from", line, None)
    assert with_not.k_sites == 20


def test_table_shows_both_variants() -> None:
    row = {"sites": 20, "became": 15, "was": 9, "became_and_was": 8, "not": 6}
    out = {
        "search": "s4", "title": "Solar", "years": "2018->2023", "top": 20, "not": "s6", "not_title": "Forest",
        "not_max": 0.72, "as_ran": row, "was_not": row | {"not": 1}, "usd": 0.05, "calls": 120,
    }  # fmt: skip
    text = table(out)
    assert "was_not = s6 Forest (line 0.720)" in text
    assert "was_not" in text.splitlines()[-5]
