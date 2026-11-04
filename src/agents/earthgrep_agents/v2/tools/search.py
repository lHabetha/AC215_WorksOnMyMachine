"""The `search` tool (P36): runs one round of a search and saves it with its results.

The direction always follows the type. `initial` = the mean of the accepted examples (needs >= 3, G2); `refine` =
anchored LR, a direction function agent 4 registers in `SearchTool(directions=...)`. Everything after the scan is
shared: matching results to the search's known places (a place checked before keeps its id and label), the round
row with its fingerprint (G4), results, the `round` event, the `changed` line and the tool output.

`plan_fingerprint` is what the G4 gate calls before the tool runs; the tool also refuses an identical round itself.
"""

import hashlib
import json
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

import numpy as np

from earthgrep.agent_schemas import (
    MAX_BEST_CELLS,
    MIN_EXAMPLES,
    BestCell,
    CheckBias,
    EventType,
    ExampleSource,
    Gate,
    Label,
    LrInfo,
    Place,
    PlaceOrigin,
    Resolution,
    Result,
    ResultItem,
    Round,
    RoundData,
    Scope,
    Search,
    SearchType,
    ToolStatus,
    layer_name,
    new_id,
    tier_of,
)
from earthgrep.chats import ChatStore, latest_labels
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import ScanRule, ScanStats, SearchV2Request, SearchV2Response, SiteV2, VectorsCellsRequest
from earthgrep_agents.backends import SearchError
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import SearchIn, SearchOut, TopResult
from earthgrep_agents.v2.tools.common import (
    ToolFail,
    changed_line,
    fail_result,
    load_search,
    result_ref,
    scan_in_scope,
)

log = get_logger("agents")

SAME_PLACE_M = 150.0  # a result this close to a known place (or sharing a cell) is that place


@dataclass
class RoundScan:
    """What a direction function returns: the direction it searched with and the places it found."""

    direction: list[float]  # 64 (initial) or 65 (refine: w + gamma*m, then b)
    sites: list[SiteV2]
    stats: ScanStats
    lr: LrInfo | None = None
    label_count: int = 0  # labels the fit saw (refine)
    warnings: list[str] = field(default_factory=list)


DirectionFn = Callable[[ToolContext, Search, Scope, list[Place], list[Label]], Awaitable[RoundScan]]


def accepted_examples(places: list[Place]) -> list[Place]:
    return [p for p in places if p.origin is PlaceOrigin.example and p.accepted]


RESULT_REF = "result/"  # Place.ref of an example taken from an earlier result: "result/<that place's id>"
MAX_POINTS = 500  # POST /v1/vectors takes at most this many points
MAX_POLYGONS = 50  # ... and outlines


def copied_from(p: Place) -> UUID | None:
    """The result place an example was taken from (find_examples source=results), else None."""
    if p.source is not ExampleSource.results or not p.ref or not p.ref.startswith(RESULT_REF):
        return None
    try:
        return UUID(p.ref.removeprefix(RESULT_REF))
    except ValueError:
        return None


def example_items(examples: list[Place]) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Points and outlines for POST /v1/vectors. Outlines (the first MAX_POLYGONS) give their own cells; an example
    taken from an earlier result gives its best cells as points (ids "<place id>#<i>"), because its outline is only the
    result's bounding box, which holds other land too; any other example the cell under its point. Points stay within
    MAX_POINTS: result examples share what the others leave, at least one cell each."""
    from_results = [p for p in examples if p.source is ExampleSource.results and p.best_cells]
    res_ids = {p.id for p in from_results}
    polys = [
        p for p in examples
        if p.id not in res_ids and p.geometry and p.geometry.get("type") in ("Polygon", "MultiPolygon")
    ][:MAX_POLYGONS]  # fmt: skip
    poly_ids = {p.id for p in polys}
    points: list[dict[str, object]] = [
        {"id": str(p.id), "lon": p.lon, "lat": p.lat} for p in examples if p.id not in poly_ids | res_ids
    ]
    if from_results:
        per = max(1, min(MAX_BEST_CELLS, (MAX_POINTS - len(points)) // len(from_results)))
        points += [
            {"id": f"{p.id}#{i}", "lon": c.lon, "lat": c.lat}
            for p in from_results
            for i, c in enumerate(sorted(p.best_cells, key=lambda c: -c.score)[:per])
        ]
    return points[:MAX_POINTS], [{"id": str(p.id), "geometry": p.geometry} for p in polys]


def item_place(item_id: str) -> str:
    """The place id of a /v1/vectors item ("<place id>#<i>" for a result example's cell)."""
    return item_id.split("#", 1)[0]


async def example_mean(ctx: ToolContext, scope: Scope, examples: list[Place]) -> list[float]:
    """The initial direction (and LR's anchor m): the normalized mean of the examples' vectors at the scope's
    resolution, 2025 (POST /v1/vectors, see example_items). Each example counts once: a result example's cells are
    averaged first."""
    points, polygons = example_items(examples)
    req = VectorsCellsRequest(
        points=points, polygons=polygons, layer=layer_name(scope.resolution_m, scope.year), return_cells=False
    )
    resp = await ctx.search.vector_cells(req)
    per_place: dict[str, list[list[float]]] = {}
    for it in resp.get("items", []):
        if it.get("valid") and it.get("vector"):
            per_place.setdefault(item_place(str(it["id"])), []).append(it["vector"])
    vecs = [np.mean(np.asarray(v, dtype=np.float64), axis=0) for v in per_place.values()]
    if len(vecs) < MIN_EXAMPLES:
        raise ToolFail(
            ToolStatus.error, f"only {len(vecs)} of {len(examples)} examples have vectors in our data",
            "Add examples inside our coverage with find_examples.",
        )  # fmt: skip
    m = np.mean(np.asarray(vecs, dtype=np.float64), axis=0)
    return (m / np.linalg.norm(m)).round(6).tolist()


async def initial_scan(
    ctx: ToolContext, search: Search, scope: Scope, examples: list[Place], labels: list[Label]
) -> RoundScan:
    m = await example_mean(ctx, scope, examples)

    async def scan(scope_id: str | None) -> SearchV2Response:
        req = SearchV2Request(
            regions=scope.regions or ["US"], scope_id=scope_id, layer=layer_name(scope.resolution_m),
            vector=m, k_sites=search.potential_results, scan_rule=ScanRule.base, return_cells=True,
        )  # fmt: skip
        return await ctx.search.search(req)

    resp = await scan_in_scope(ctx, scope, scan)
    return RoundScan(direction=m, sites=resp.sites, stats=resp.stats)


def current_bias(labels: list[Label]) -> CheckBias:
    """The check bias in use: the one of the search's newest label."""
    return max(labels, key=lambda lab: lab.created_at).bias if labels else CheckBias.none


def round_fingerprint(
    *, type: SearchType, scope_id: UUID, resolution_m: Resolution, potential_results: int,
    example_ids: list[UUID], labels: list[Label],
) -> str:  # fmt: skip
    """G4: a round is new when it differs in scope, resolution, type, potential results or examples; a refine round
    also when the labels it fits on changed (labels and their bias cannot move an initial direction)."""
    body: dict[str, object] = {
        "type": type.value, "scope": str(scope_id), "res": int(resolution_m), "k": potential_results,
        "examples": sorted(str(i) for i in example_ids),
    }  # fmt: skip
    if type is not SearchType.initial:
        latest = latest_labels(labels).values()
        body["labels"] = sorted(f"{lab.place_id}:{lab.label.value}:{lab.source.value}" for lab in latest)
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:32]


async def plan_fingerprint(store: ChatStore, search_id: UUID, type: SearchType) -> str | None:
    """The fingerprint the next round of this type would get (None without a scope). For the G4 gate."""
    s = await store.get_search(search_id)
    if s is None or s.scope_id is None or s.resolution_m is None:
        return None
    return round_fingerprint(
        type=type, scope_id=s.scope_id, resolution_m=s.resolution_m, potential_results=s.potential_results,
        example_ids=[p.id for p in accepted_examples(await store.get_places(search_id))],
        labels=await store.labels_for_search(search_id),
    )  # fmt: skip


def _match(sites: list[SiteV2], known: list[Place]) -> list[Place | None]:
    """For each site the known place it is (shares a best cell, else within SAME_PLACE_M), each place used once."""
    cell_owner = {c.cell_id: p for p in known for c in p.best_cells}
    xy = np.array([[p.lon, p.lat] for p in known]) if known else np.zeros((0, 2))
    used: set[UUID] = set()
    out: list[Place | None] = []
    for s in sites:
        hit = next((cell_owner[c.cell_id] for c in s.cells or [] if c.cell_id in cell_owner), None)
        if (hit is None or hit.id in used) and len(xy):
            d = np.hypot((xy[:, 0] - s.lon) * 111_320 * np.cos(np.radians(s.lat)), (xy[:, 1] - s.lat) * 110_574)
            hit = next((known[i] for i in np.argsort(d) if d[i] <= SAME_PLACE_M and known[i].id not in used), None)
        if hit is not None and hit.id in used:
            hit = None
        if hit is not None:
            used.add(hit.id)
        out.append(hit)
    return out


def result_item(r: Result, p: Place, lab: Label | None) -> ResultItem:
    """A round's result as the app lists it (round event, show, export)."""
    return ResultItem(
        place_id=r.place_id, rank=r.rank, score=r.score, tier=tier_of(lab.label if lab else None),
        check_score=lab.score if lab else None, reason=lab.reason if lab else None, lon=p.lon, lat=p.lat,
        geometry=p.geometry, area_m2=p.area_m2, region=p.region, chip_id=lab.chip_id if lab else None,
    )  # fmt: skip


def _new_place(search_id: UUID, s: SiteV2, now: datetime) -> Place:
    w, so, e, n = s.bbox
    return Place(
        id=new_id(), search_id=search_id, origin=PlaceOrigin.result, source="search", ref=s.site_id, lon=s.lon,
        lat=s.lat, geometry={"type": "Polygon", "coordinates": [[[w, so], [e, so], [e, n], [w, n], [w, so]]]},
        area_m2=s.area_m2, region=s.region, created_at=now,
        best_cells=[BestCell(cell_id=c.cell_id, score=c.score or 0.0, lon=c.lon, lat=c.lat) for c in s.cells or []],
    )  # fmt: skip


class SearchTool:
    name = "search"
    input_model = SearchIn
    output_model = SearchOut

    def __init__(self, directions: dict[SearchType, DirectionFn] | None = None) -> None:
        self.directions: dict[SearchType, DirectionFn] = {SearchType.initial: initial_scan} | (directions or {})

    async def run(self, ctx: ToolContext, inp: SearchIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, SearchOut, f, search_id=inp.search_id)
        except SearchError as e:
            fail = ToolFail(ToolStatus.error, str(e)[:200], "Try again in a moment, or tell the user search is down.")
            return await fail_result(ctx, SearchOut, fail, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: SearchIn) -> ToolResult:
        t0 = time.monotonic()
        loaded = await load_search(ctx, inp.search_id)
        search, scope = loaded.search, loaded.scope
        assert scope is not None  # load_search refuses without one
        direction_fn = self.directions.get(inp.type)
        if direction_fn is None or (inp.type is SearchType.refine and not ctx.settings.lr_enabled):
            raise ToolFail(ToolStatus.error, f"{inp.type.value} search is not available yet", "Use type=initial.")
        places = await ctx.store.get_places(search.id)
        labels = await ctx.store.labels_for_search(search.id)
        examples = accepted_examples(places)
        if inp.type is SearchType.initial and len(examples) < MIN_EXAMPLES:
            raise ToolFail(
                ToolStatus.refused, f"{len(examples)} accepted examples, an initial search needs {MIN_EXAMPLES}",
                "Collect more examples with find_examples.", Gate.G2,
            )  # fmt: skip
        rounds = await ctx.store.list_rounds(search.id)
        fp = round_fingerprint(
            type=inp.type, scope_id=scope.id, resolution_m=scope.resolution_m,
            potential_results=search.potential_results, example_ids=[p.id for p in examples], labels=labels,
        )  # fmt: skip
        same = next((r for r in rounds if r.fingerprint == fp), None)
        if same is not None:
            raise ToolFail(
                ToolStatus.refused, f"identical to round {same.n}",
                "Change something real first: new examples, a differently biased check, the scope or the type.",
                Gate.G4,
            )  # fmt: skip

        scan = await direction_fn(ctx, search, scope, examples, labels)
        now = datetime.now(UTC)
        matched = _match(scan.sites, places)
        new_places = [_new_place(search.id, s, now) for s, m in zip(scan.sites, matched, strict=True) if m is None]
        await ctx.store.add_places(new_places)
        fresh = iter(new_places)
        place_ids = [m.id if m is not None else next(fresh).id for m in matched]
        n = len(rounds) + 1
        rnd = Round(
            id=new_id(), search_id=search.id, n=n, type=inp.type, message_id=ctx.message_id, scope_id=scope.id,
            resolution_m=scope.resolution_m, potential_results=search.potential_results, direction=scan.direction,
            fingerprint=fp, example_ids=[p.id for p in examples], label_count=scan.label_count,
            check_bias=current_bias(labels), lr=scan.lr, cells_in_scope=scan.stats.cells_in_scope,
            cells_scanned=scan.stats.cells_scanned, ms_search=scan.stats.ms, created_at=now,
        )  # fmt: skip
        results = [
            Result(round_id=rnd.id, place_id=pid, rank=i, score=s.similarity)
            for i, (pid, s) in enumerate(zip(place_ids, scan.sites, strict=True), 1)
        ]
        await ctx.store.add_round(rnd, results)
        await ctx.store.update_search(search.id, rounds=n)
        if inp.type is SearchType.refine:
            ctx.refine_rounds += 1

        known = {p.id: p for p in places} | {p.id: p for p in new_places}
        prev_examples = set(rounds[-1].example_ids) if rounds else set()
        added_sources = {known[i].source for i in rnd.example_ids if i not in prev_examples} if rounds else set()
        changed = changed_line(rounds[-1] if rounds else None, rnd, {str(s) for s in added_sources})
        latest = latest_labels(labels)
        items = [result_item(r, known[r.place_id], latest.get(r.place_id)) for r in results]
        tiers = dict(Counter(it.tier for it in items))
        await ctx.events.emit(
            EventType.round,
            RoundData(
                search_id=search.id, round_id=rnd.id, n=n, type=inp.type, resolution_m=scope.resolution_m,
                results=items, tier_counts=tiers, changed=changed,
            ),
        )  # fmt: skip

        labelled = sum(it.check_score is not None for it in items)
        secs = round(time.monotonic() - t0, 2)
        to_check = len(items) - labelled
        out = SearchOut(
            status=ToolStatus.ok,
            next=(
                f"Run check on round {n}: {to_check} new places to check, {labelled} keep their labels."
                if items else "No places found: try other examples, another type or a wider scope."
            ),
            budget=await ctx.budget(), warnings=scan.warnings, search_id=search.handle, round=n, type=inp.type,
            results=len(items), already_labelled=labelled, cells_in_scope=scan.stats.cells_in_scope,
            cells_scanned=scan.stats.cells_scanned, seconds=secs, changed=changed,
            top=[
                TopResult(ref=result_ref(n, it.rank), score=round(it.score, 4), region=it.region, tier=it.tier)
                for it in items[:10]
            ],
        )  # fmt: skip
        log.info(
            "v2 search round",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "round": n,
                   "type": inp.type.value, "results": len(items), "labelled": labelled, "seconds": secs},
        )  # fmt: skip
        summary = (
            f"{search.handle} round {n} ({inp.type.value}): {len(items)} places, {labelled} already labelled, "
            f"{(scan.stats.cells_scanned or 0) / 1e6:.1f} M cells in {secs:.1f} s"
        )
        return ToolResult(output=out, summary=summary, search_id=search.id)
