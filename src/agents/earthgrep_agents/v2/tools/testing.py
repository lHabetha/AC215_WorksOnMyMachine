"""Test support for the v2 tools: a search with a scope and checked examples in a fake context's store, so a tool
test (or the scripted model) can start from "examples are ready" without running set_scope and find_examples."""

from datetime import UTC, datetime, timedelta
from typing import Any

from earthgrep.agent_schemas import (
    CheckLabel,
    ConceptCard,
    ExampleSource,
    Label,
    LabelSource,
    Place,
    PlaceOrigin,
    Resolution,
    Scope,
    Search,
    new_id,
)
from earthgrep_agents.v2.api import ToolContext

CARD = ConceptCard(label="Golf course", features=["fairways", "greens", "bunkers"], look_alikes=["park"])


async def seed_search(
    ctx: ToolContext,
    examples: int = 8,
    rejected: int = 1,
    regions: tuple[str, ...] = ("US-MA",),
    resolution_m: Resolution = Resolution.m40,
    possible: bool = True,
    title: str = "Golf courses",
    **time: Any,
) -> Search:
    """Opens s<n> in ctx's chat with a whole-region scope and `examples` accepted (+ `rejected`) example places with
    Haiku labels. Fills ctx.handles and ctx.search_id. `time`: time_kind, year, year_from, direction of the scope."""
    s = await ctx.store.open_search(ctx.chat_id, title, CARD)
    now = datetime.now(UTC)
    scope = Scope(
        id=new_id(), search_id=s.id, kind="regions", label="Massachusetts", regions=list(regions),
        resolution_m=resolution_m, cells=13_000_000, coverage=1.0, search_possible=possible,
        reason=None if possible else "outside our countries", created_at=now, **time,
    )  # fmt: skip
    await ctx.store.add_scope(scope)
    s = await ctx.store.update_search(
        s.id, scope_id=scope.id, resolution_m=resolution_m, search_possible=possible, expected_results=50, **time
    )
    places, labels = [], []
    for i in range(examples + rejected):
        ok = i < examples
        p = Place(
            id=new_id(), search_id=s.id, origin=PlaceOrigin.example, source=ExampleSource.osm, name=f"Golf {i}",
            ref=f"way/{1000 + i}", lon=-71.5 + 0.1 * i, lat=42.3, region="US-MA", accepted=ok,
            created_at=now + timedelta(milliseconds=i),
        )  # fmt: skip
        places.append(p)
        lab = CheckLabel.sure_yes if ok else CheckLabel.sure_no
        labels.append(
            Label(
                id=new_id(),
                search_id=s.id,
                place_id=p.id,
                label=lab,
                score=lab.score,
                source=LabelSource.haiku,
                reason="example check",
                lon=p.lon,
                lat=p.lat,
                created_at=now,
            )
        )
    await ctx.store.add_places(places)
    await ctx.store.add_labels(labels)
    ctx.handles[s.handle] = s.id
    ctx.search_id = s.id
    return s
