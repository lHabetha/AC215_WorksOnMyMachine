"""Which example places go on the map with a round, shared by the agent's `show` tool and the public agent API.

`show` (earthgrep_agents.v2.tools.show) puts the round's places on the map and, after them, the search's examples
that the check left unsure (Linus, 30 Oct 2026). The API answer must list the same places as the map, so both read
the rule from here.
"""

from uuid import UUID

from earthgrep.agent_schemas import MAX_POTENTIAL, MAX_SHOWN, CheckLabel, Label, Place, PlaceOrigin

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
