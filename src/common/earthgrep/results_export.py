"""JSON and CSV export of every result of a search round (P37), with tier, check score, search score, round,
resolution and year. The cap of 250 shown places does not apply: the export has all results (up to 500).

Reads only through the ChatStore, so the API (download route) and the agent can both use it.
"""

import csv
import io
import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import MAX_POTENTIAL, tier_of
from earthgrep.chats import ChatStore, latest_labels
from earthgrep.showing import ENERGY_COLUMNS, energy_columns, energy_of_show, example_refs, shown_examples

COLUMNS = (
    "search", "round", "type", "rank", "ref", "tier", "check_score", "search_score", "reason", "instead",
    "lon", "lat", "region", "area_m2", "resolution_m", "year", "scope",
)  # fmt: skip
ATTRIBUTION = (
    "The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC-BY 4.0). "
    "Example places: (c) OpenStreetMap contributors (ODbL)."
)


async def export_rows(store: ChatStore, search_id: UUID, round_n: int | None = None) -> list[dict[str, Any]]:
    """One row per result of the round (default: the latest), in rank order. [] when the search has no such round."""
    search = await store.get_search(search_id)
    rounds = await store.list_rounds(search_id)
    rnd = next((r for r in rounds if r.n == round_n), None) if round_n else (rounds[-1] if rounds else None)
    if search is None or rnd is None:
        return []
    scope = await store.get_scope(rnd.scope_id)
    results = await store.results_for_round(rnd.id)
    places = {p.id: p for p in await store.get_places(search_id, [r.place_id for r in results])}
    labels = latest_labels(await store.labels_for_search(search_id))
    # The round's last show had an energy filter: capacity columns, and `energy_shown` = it passed the filter.
    energy = energy_of_show(await store.steps_for_search(search_id), rnd.n)
    rows = []
    for r in results:
        p, lab = places[r.place_id], labels.get(r.place_id)
        rows.append({
            "search": search.handle, "round": rnd.n, "type": rnd.type.value, "rank": r.rank,
            "ref": f"r{rnd.n}.{r.rank}", "tier": tier_of(lab.label if lab else None).value,
            "check_score": lab.score if lab else None, "search_score": round(r.score, 6),
            "reason": lab.reason if lab else None, "instead": lab.instead if lab else None,
            "lon": round(p.lon, 6), "lat": round(p.lat, 6), "region": p.region, "area_m2": p.area_m2,
            "resolution_m": int(rnd.resolution_m), "year": rnd.year, "scope": scope.label if scope else None,
        })  # fmt: skip
        if energy is not None:
            rows[-1] |= energy_columns(energy[1].get(r.place_id)) | {"energy_shown": r.place_id in set(energy[0])}
    return rows


def columns(rows: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """COLUMNS, plus the capacity columns when the rows have them (a show with an energy filter)."""
    return (*COLUMNS, *ENERGY_COLUMNS) if any("capacity_source" in r for r in rows) else COLUMNS


async def shown_example_rows(store: ChatStore, search_id: UUID, round_n: int) -> list[dict[str, Any]]:
    """The examples the map shows after round `round_n`'s own places (earthgrep.showing), as rows like the round's:
    rank continues after the round's last, ref is the example's e-ref, search_score 0, example True."""
    search = await store.get_search(search_id)
    rnd = next((r for r in await store.list_rounds(search_id) if r.n == round_n), None)
    if search is None or rnd is None:
        return []
    results = await store.results_for_round(rnd.id)
    places = await store.get_places(search_id)
    labels = latest_labels(await store.labels_for_search(search_id))
    scope = await store.get_scope(rnd.scope_id)
    refs = example_refs(places)
    rows = []
    for i, p in enumerate(shown_examples(places, labels, {r.place_id for r in results}, len(results))):
        lab = labels.get(p.id)
        rows.append({
            "search": search.handle, "round": rnd.n, "type": rnd.type.value,
            "rank": min(len(results) + 1 + i, MAX_POTENTIAL), "ref": refs.get(p.id),
            "tier": tier_of(lab.label if lab else None).value, "check_score": lab.score if lab else None,
            "search_score": 0.0, "reason": lab.reason if lab else None, "instead": lab.instead if lab else None,
            "lon": round(p.lon, 6), "lat": round(p.lat, 6), "region": p.region, "area_m2": p.area_m2,
            "resolution_m": int(rnd.resolution_m), "year": rnd.year, "scope": scope.label if scope else None,
            "example": True,
        })  # fmt: skip
    return rows


def to_json(rows: list[dict[str, Any]]) -> str:
    return json.dumps({"attribution": ATTRIBUTION, "count": len(rows), "results": rows}, ensure_ascii=False)


def to_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns(rows), lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    w.writerows({k: ("" if v is None else v) for k, v in row.items()} for row in rows)
    return buf.getvalue()
