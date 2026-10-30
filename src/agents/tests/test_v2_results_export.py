"""JSON and CSV export of every result of a round (P37), past the 250 shown cap."""

import csv
import io
import json
from datetime import UTC, datetime

from earthgrep.agent_schemas import CheckLabel, Label, LabelSource, SearchType, new_id
from earthgrep.results_export import COLUMNS, export_rows, to_csv, to_json
from earthgrep_agents.v2.fakes import make_context
from earthgrep_agents.v2.schemas import SearchIn
from earthgrep_agents.v2.tools.search import SearchTool
from earthgrep_agents.v2.tools.testing import seed_search


async def test_export_has_every_result_with_tier_and_round() -> None:
    ctx = await make_context()
    s = await seed_search(ctx)
    assert await export_rows(ctx.store, s.id) == []
    await ctx.store.update_search(s.id, potential_results=300)
    await SearchTool().run(ctx, SearchIn(search_id="s1", type=SearchType.initial))
    rnd = (await ctx.store.list_rounds(s.id))[0]
    first = (await ctx.store.results_for_round(rnd.id))[0]
    await ctx.store.add_labels([
        Label(
            id=new_id(), search_id=s.id, place_id=first.place_id, label=CheckLabel.sure_no, score=-1.0,
            source=LabelSource.haiku, reason="a park, no greens", instead="park", lon=0, lat=0,
            created_at=datetime.now(UTC),
        )
    ])  # fmt: skip
    rows = await export_rows(ctx.store, s.id)
    assert len(rows) == 300
    assert rows[0]["ref"] == "r1.1"
    assert (rows[0]["tier"], rows[0]["check_score"], rows[0]["instead"]) == ("sure_no", -1.0, "park")
    assert (rows[1]["tier"], rows[1]["check_score"]) == ("unchecked", None)
    assert (rows[0]["round"], rows[0]["type"], rows[0]["resolution_m"], rows[0]["year"]) == (1, "initial", 40, 2025)
    assert rows[0]["scope"] == "Massachusetts"
    assert await export_rows(ctx.store, s.id, round_n=2) == []

    doc = json.loads(to_json(rows))
    assert doc["count"] == 300
    assert "AlphaEarth" in doc["attribution"]
    parsed = list(csv.DictReader(io.StringIO(to_csv(rows))))
    assert len(parsed) == 300
    assert tuple(parsed[0]) == COLUMNS
    assert parsed[0]["reason"] == "a park, no greens"
    assert parsed[1]["check_score"] == ""
