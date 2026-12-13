"""Which example places go on the map with a round, shared by the agent's `show` tool and the public agent API.

`show` (earthgrep_agents.v2.tools.show) puts the round's places on the map and, after them, the search's examples
that the check left unsure (Linus, 30 Oct 2026). The API answer must list the same places as the map, so both read
the rule from here.
"""

from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import MAX_POTENTIAL, MAX_SHOWN, CheckLabel, Label, Place, PlaceOrigin, Step

LENIENT_REASON = "lenient: trusted source on coarse imagery"


def example_refs(places: list[Place]) -> dict[UUID, str]:
    """e1, e2, ... for the search's examples (accepted or not) in the order they were added."""
    ex = sorted((p for p in places if p.origin is PlaceOrigin.example), key=lambda p: p.created_at)
    return {p.id: f"e{i}" for i, p in enumerate(ex, 1)}


def unsure_examples(examples: list[Place], labels: dict[UUID, Label]) -> list[Place]:
    """The examples shown with every round whatever the filter (Linus, 30 Oct): those Haiku scored unsure (0), kept as
    unsure or raised to likely_yes by the lenient rule for trusted sources on coarse images."""
    out = []
    for p in examples:
        lab = labels.get(p.id)
        if lab and (lab.label is CheckLabel.unsure or LENIENT_REASON in (lab.cap_reason or "")):
            out.append(p)
    return out


def example_room(n_items: int) -> int:
    """How many of those examples a round of `n_items` results shows: at most a fifth of MAX_SHOWN."""
    return max(0, min(MAX_SHOWN // 5, MAX_POTENTIAL - n_items))


def shown_examples(places: list[Place], labels: dict[UUID, Label], round_ids: set[UUID], n_items: int) -> list[Place]:
    """The examples `show` adds after a round's own places, in order: unsure examples not in the round, up to the
    room. `places`: all of the search's places; `round_ids`: the place ids of the round's results."""
    all_ex = [p for p in places if p.origin is PlaceOrigin.example]
    return [p for p in unsure_examples(all_ex, labels) if p.id not in round_ids][: example_room(n_items)]


# ---- energy (show with an energy filter, US power plants; docs/ms5/energy-capacity.md) ----------------------------
# `show` stores, next to its output (agent_steps.output, never sent to the model), the places it showed
# ("energy_place_ids", display order) and each result's facts ("energy_facts", place id -> EnergyFacts as JSON). The
# API and the files read them from here, so they list the same places and capacities as the map.

ENERGY_COLUMNS = (
    "capacity_mw", "capacity_low_mw", "capacity_high_mw", "storage_mwh", "first_year", "built_from", "built_to",
    "capacity_estimate", "capacity_source", "plant_name",
)  # fmt: skip


def energy_columns(facts: dict[str, Any] | None) -> dict[str, Any]:
    """Export columns of one result's facts (all None without facts)."""
    f = facts or {}
    return {
        "capacity_mw": f.get("capacity_mw"), "capacity_low_mw": f.get("capacity_low_mw"),
        "capacity_high_mw": f.get("capacity_high_mw"), "storage_mwh": f.get("storage_mwh"),
        "first_year": f.get("first_year"), "built_from": f.get("built_from"), "built_to": f.get("built_to"),
        "capacity_estimate": f.get("estimate") if facts else None, "capacity_source": f.get("source"),
        "plant_name": f.get("name"),
    }  # fmt: skip


ShowEnergy = tuple[list[UUID], dict[UUID, dict[str, Any]]]  # shown place ids, facts per place id


def energy_of_show(steps: list[Step], round_n: int | None = None) -> ShowEnergy | None:
    """The last successful `show` among `steps` (of one search) when it had an energy filter, for `round_n` if
    given: (shown place ids in display order, facts per place id). None otherwise."""
    shows = [s for s in steps if s.name == "show" and s.status in (None, "ok") and s.output]
    if not shows:
        return None
    out = shows[-1].output or {}
    if "energy_place_ids" not in out or (round_n is not None and out.get("round") != round_n):
        return None
    ids = [UUID(x) for x in out["energy_place_ids"]]
    facts = {UUID(k): v for k, v in (out.get("energy_facts") or {}).items()}
    return ids, facts
