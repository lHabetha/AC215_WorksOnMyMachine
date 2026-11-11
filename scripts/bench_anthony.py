"""Anthony's benchmark (11 Nov 2026): six year and change queries, five over New England and one over Massachusetts.

    uv run python -u scripts/bench.py run https://luka.earthgrep.com --email ... --prompts bench_anthony --repeat 2

Every query is its own chat (one message, kind results). There is no frozen truth for these: OSM says what stands
today, not when it was built, so no precision or recall is scored. A row passes when the agent behaved (the v2 rules),
showed at least one place, searched the right regions, and the round it showed has the asked years and direction
(tool doc set_scope: "since 2020" is 2020 to 2025; a single year is `older_year`). The row also carries `shown` and
`yes_shown` (places Haiku labelled yes on the before/after photos), which bench.py adds to every row without truth.
"""

import os
import sys
from typing import Any

from earthgrep.agent_schemas import FinalKind
from earthgrep_agents.v2.evals.rules import Expect

sys.path.insert(0, os.path.dirname(__file__))
from live_prompts import Check, Prompt

NEW_ENGLAND = ("US-CT", "US-MA", "US-ME", "US-NH", "US-RI", "US-VT")  # Anthony's region list


def asks(regions: tuple[str, ...], year_from: int | None, year: int, direction: str | None) -> Check:
    """The shown round has these years and direction, and its search's scope is exactly these regions."""

    def check(job: dict[str, Any], tools: list[str]) -> list[str]:
        data = {t: [e["data"] for e in job["events"] if e["type"] == t] for t in ("show", "round", "scope")}
        if not data["show"]:
            return ["no show event"]
        shown = next((r for r in data["round"] if r["round_id"] == data["show"][-1]["round_id"]), None)
        if shown is None:
            return ["the shown round has no round event"]
        want = (year_from, year, direction)
        got = (shown.get("year_from"), shown.get("year"), shown.get("direction"))
        bad = [f"shown round is {got}, want {want}"] if got != want else []
        scopes = [s["scope"].get("regions") or [] for s in data["scope"] if s["search_id"] == shown["search_id"]]
        if not scopes or sorted(scopes[-1]) != sorted(regions):
            bad.append(f"scope regions {scopes[-1] if scopes else None}, want {list(regions)}")
        return bad

    return check


def was_search(job: dict[str, Any], tools: list[str]) -> list[str]:
    """A change with two things names the earlier thing's search in `search(was=...)` (tool doc search)."""
    starts = [e["data"] for e in job["events"] if e["type"] == "tool_start" and e["data"]["tool"] == "search"]
    return [] if any(s.get("input", {}).get("was") for s in starts) else ["no search call with `was`"]


# name, text, regions, year_from, year, direction, extra checks
QUERIES: list[tuple[str, str, tuple[str, ...], int | None, int, str | None, tuple[Check, ...]]] = [
    ("solar_built_ne", "Solar farms built between 2018 and 2023 in New England", NEW_ENGLAND, 2018, 2023, "gained", ()),
    ("farm_to_solar_ne", "Farmland converted to solar between 2017 and 2024 in New England", NEW_ENGLAND, 2017, 2024,
     "gained", (was_search,)),
    ("forest_lost_ne", "Forest lost since 2020 in New England", NEW_ENGLAND, 2020, 2025, "lost", ()),
    ("developed_ne", "Land that became developed since 2017 in New England", NEW_ENGLAND, 2017, 2025, "gained", ()),
    ("golf_new_ne", "New golf courses built between 2017 and 2023 in New England", NEW_ENGLAND, 2017, 2023, "gained",
     ()),
    ("solar_ma_2019", "Solar farms in MA in 2019", ("US-MA",), None, 2019, None, ()),
]  # fmt: skip

PROMPTS = [
    Prompt(name, name, text, Expect(kind=FinalKind.results, shown_min=1), (asks(regions, y0, y1, d), *extra))
    for name, text, regions, y0, y1, d, extra in QUERIES
]
