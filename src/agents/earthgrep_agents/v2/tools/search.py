"""The `search` tool (P36): runs one round of a search and saves it with its results.

The direction always follows the type. `initial` = the mean of the accepted examples (needs >= 3, G2); `refine` =
anchored LR, a direction function agent 4 registers in `SearchTool(directions=...)`. Everything after the scan is
shared: matching results to the search's known places (a place checked before keeps its id and label), the round
row with its fingerprint (G4), results, the `round` event, the `changed` line and the tool output.

`plan_fingerprint` is what the G4 gate calls before the tool runs; the tool also refuses an identical round itself.
"""

import asyncio
import functools
import hashlib
import json
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

import numpy as np

from earthgrep.agent_schemas import (
    CHANGE_LINE_PERCENTILE,
    MAX_BEST_CELLS,
    MIN_EXAMPLES,
    NO_LINE,
    SAME_THING_COS,
    YEAR,
    BestCell,
    ChangeInfo,
    ChangeMethod,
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
from earthgrep.search_v2 import (
    ChangeCondition,
    ChangeRequest,
    ChangeResponse,
    ScanRule,
    ScanStats,
    SearchV2Request,
    SearchV2Response,
    SiteV2,
    VectorsCellsRequest,
)
from earthgrep_agents.backends import SearchError
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import SearchIn, SearchOut, TopResult
from earthgrep_agents.v2.tools.checking import check_time, labels_at
from earthgrep_agents.v2.tools.common import (
    ToolFail,
    changed_line,
    fail_result,
    load_search,
    result_ref,
    round_time,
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
    change: ChangeInfo | None = None  # a change round
    example_ids: list[Place] | None = None  # the examples used, when not every accepted one (older years, change)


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


async def place_vectors(ctx: ToolContext, resolution_m: int, year: int, examples: list[Place]) -> dict[str, np.ndarray]:
    """Each example's unit vector in one year (POST /v1/vectors, see example_items), by place id. A result
    example's cells are averaged first; examples outside our data are missing."""
    points, polygons = example_items(examples)
    req = VectorsCellsRequest(
        points=points, polygons=polygons, layer=layer_name(resolution_m, year), return_cells=False
    )
    resp = await ctx.search.vector_cells(req)
    per_place: dict[str, list[list[float]]] = {}
    for it in resp.get("items", []):
        if it.get("valid") and it.get("vector"):
            per_place.setdefault(item_place(str(it["id"])), []).append(it["vector"])
    out = {}
    for pid, v in per_place.items():
        m = np.mean(np.asarray(v, dtype=np.float64), axis=0)
        if np.linalg.norm(m) > 0:
            out[pid] = m / np.linalg.norm(m)
    return out


def unit_mean(vecs: list[np.ndarray], n_examples: int) -> list[float]:
    """The normalized mean of the examples' vectors: the initial direction (and LR's anchor m)."""
    if len(vecs) < MIN_EXAMPLES:
        raise ToolFail(
            ToolStatus.error, f"only {len(vecs)} of {n_examples} examples have vectors in our data",
            "Add examples inside our coverage with find_examples.",
        )  # fmt: skip
    m = np.mean(np.asarray(vecs, dtype=np.float64), axis=0)
    return (m / np.linalg.norm(m)).round(6).tolist()


async def example_mean(ctx: ToolContext, scope: Scope, examples: list[Place]) -> list[float]:
    """The initial direction: the normalized mean of the examples' vectors at the scope's resolution and year.
    Each example counts once."""
    vecs = await place_vectors(ctx, scope.resolution_m, scope.year, examples)
    return unit_mean(list(vecs.values()), len(examples))


@dataclass
class Existed:
    """The examples that already looked like themselves in every year a search needs (examples are things that exist
    now: OSM and Wikidata describe the ground today), with their vectors per year."""

    kept: list[Place]  # the thing in every year asked
    dropped: list[Place]
    vectors: dict[int, dict[str, np.ndarray]]  # year -> place id -> unit vector
    by_year: dict[int, list[Place]] = field(default_factory=dict)  # year asked -> the examples that were the thing then


async def existed_in(ctx: ToolContext, scope: Scope, examples: list[Place], years: list[int]) -> Existed:
    """Keeps an example when its vector in each of `years` agrees with its 2025 vector (cos >= SAME_THING_COS): it
    stood there then. A solar farm built in 2022 is no example of a solar farm in 2019. `by_year` holds the same test
    year by year (a change round's methods need different years)."""
    want = sorted({*years, YEAR})
    got = await asyncio.gather(*(place_vectors(ctx, scope.resolution_m, y, examples) for y in want))
    vecs = dict(zip(want, got, strict=True))

    def stood(p: Place, y: int) -> bool:
        pid = str(p.id)
        now = vecs[YEAR].get(pid)
        return now is not None and pid in vecs[y] and float(vecs[y][pid] @ now) >= SAME_THING_COS

    by_year = {y: [p for p in examples if stood(p, y)] for y in years}
    kept = [p for p in examples if all(stood(p, y) for y in years)]
    kept_ids = {p.id for p in kept}
    return Existed(kept, [p for p in examples if p.id not in kept_ids], vecs, by_year)


def need_existing(found: Existed, years: str, n: int, handle: str | None = None) -> None:
    """G2 on the examples that existed: refuse below MIN_EXAMPLES."""
    if len(found.kept) < MIN_EXAMPLES:
        on = f" on {handle}" if handle else ""
        raise ToolFail(
            ToolStatus.refused, f"only {len(found.kept)} of {n} examples{on} already existed in {years}",
            f"Find examples{on} that already stood there in {years} with find_examples (older ones: Wikidata "
            "inception dates, the web).", Gate.G2,
        )  # fmt: skip


MAX_CHANGE_REGIONS = 60  # POST /v1/change takes at most this many region ids


def scope_regions(scope: Scope, most: int | None = None) -> list[str]:
    """The scope's index regions for a whole-region request (a polygon scope sends its mask id as well)."""
    if not scope.regions:
        raise ToolFail(ToolStatus.error, "the scope has no index regions", "Call set_scope again on this search.")
    if most is not None and len(scope.regions) > most:
        raise ToolFail(
            ToolStatus.error, f"{len(scope.regions)} regions, a change search takes at most {most}",
            "Name the area with fewer, larger terms (a country instead of its states) in set_scope.",
        )  # fmt: skip
    return scope.regions


async def older_year_scan(
    ctx: ToolContext, search: Search, scope: Scope, examples: list[Place], labels: list[Label]
) -> RoundScan:
    """One older year: the examples that existed then, their mean in that year, a scan of that year's layer (read
    from S3 on the search box when it is not on local disk)."""
    found = await existed_in(ctx, scope, examples, [scope.year])
    need_existing(found, str(scope.year), len(examples))
    m = unit_mean([found.vectors[scope.year][str(p.id)] for p in found.kept], len(examples))

    async def scan(scope_id: str | None) -> SearchV2Response:
        req = SearchV2Request(
            regions=scope_regions(scope), scope_id=scope_id, layer=layer_name(scope.resolution_m, scope.year),
            vector=m, k_sites=search.potential_results, scan_rule=ScanRule.base, return_cells=True,
        )  # fmt: skip
        return await ctx.search.search(req)

    resp = await scan_in_scope(ctx, scope, scan)  # a polygon's mask works on every year's layer
    sites, warnings = resp.sites, []
    if found.dropped:
        warnings.append(f"{len(found.dropped)} of {len(examples)} examples did not exist yet in {scope.year}: left out")
    return RoundScan(direction=m, sites=sites, stats=resp.stats, warnings=warnings, example_ids=found.kept)


def change_rank(setting: str, direction: str) -> Literal["change", "thing"]:
    """POST /v1/change rank for a round: AGENT_CHANGE_RANK, where "auto" ranks gained places by how much they are
    the thing in the later year and lost places by the score change (E5, AgentSettings.change_rank)."""
    if setting == "auto":
        return "thing" if direction == "gained" else "change"
    return "thing" if setting == "thing" else "change"


async def change_lines(
    ctx: ToolContext, scope: Scope, q: np.ndarray, examples: list[Place], years: list[int]
) -> list[float]:
    """The "is X" line of each year: the CHANGE_LINE_PERCENTILE of q · v over the examples' cells in that year (up to
    20 cells per outline), as in the evaluation (docs/multiyear-new-england.md §4)."""
    points, polygons = example_items(examples)
    reqs = [
        VectorsCellsRequest(
            points=points, polygons=polygons, layer=layer_name(scope.resolution_m, y), cell_vectors=True
        )
        for y in years
    ]
    lines = []
    for y, resp in zip(years, await asyncio.gather(*(ctx.search.vector_cells(r) for r in reqs)), strict=True):
        scores = [
            float(np.asarray(c["vector"], np.float64) @ q)
            for it in resp.get("items", []) if it.get("valid")
            for c in it.get("cells") or [] if c.get("vector")
        ]  # fmt: skip
        if not scores:  # a search service without cell vectors would give lines from means: too high, no warning
            raise ToolFail(
                ToolStatus.error, f"no example cell vectors for {y} from the search service",
                "Tell the user change searches are not available right now.",
            )  # fmt: skip
        lines.append(round(float(np.percentile(scores, CHANGE_LINE_PERCENTILE)), 6))
    return lines


@dataclass
class ChangeFit:
    """What a change refine round's fit gives change_scan (refine.change_fit): the direction to query with."""

    direction: list[float]  # 64, unit
    lr: LrInfo
    label_count: int
    warnings: list[str] = field(default_factory=list)


ChangeRefit = Callable[[ToolContext, Search, Scope, list[Place], list[Label], list[float], int], Awaitable[ChangeFit]]


@dataclass
class Was:
    """The second concept of a change search: another search's accepted examples (SearchIn.was)."""

    handle: str
    examples: list[Place]
    year: Literal["earlier", "later"] = "earlier"  # the year the places had to be that thing in
    negate: bool = False  # SearchIn.was_not: the places must NOT have been that thing then


# A round's was_not conditions are dropped (and the round runs again without them) when they leave fewer places than
# this share of the search's potential results: results over precision (Linus, 10 Nov 2026).
WAS_NOT_MIN_SHARE = 0.5


async def was_condition(ctx: ToolContext, scope: Scope, was: Was, year: int) -> tuple[ChangeCondition, float, int]:
    """The "was X in the earlier year" (or "is X in the later year") condition: the other search's examples that
    were X in `year`, their mean in that year, and the line (CHANGE_LINE_PERCENTILE of their cell scores then).
    With `negate` the same line is a maximum: the place must score below it ("was not X").
    Returns it, its line and the examples dropped."""
    found = await existed_in(ctx, scope, was.examples, [year])
    need_existing(found, str(year), len(was.examples), was.handle)
    v = unit_mean([found.vectors[year][str(p.id)] for p in found.kept], len(was.examples))
    (line,) = await change_lines(ctx, scope, np.asarray(v), found.kept, [year])
    layer = "from" if was.year == "earlier" else "to"
    if was.negate:
        return ChangeCondition(vector=v, layer=layer, max=line), line, len(found.dropped)
    return ChangeCondition(vector=v, layer=layer, min=line), line, len(found.dropped)


def change_method(
    asked: str, both: int, at_anchor: int, n: int, was: Was | None, direction: str, years: tuple[int, int]
) -> tuple[ChangeMethod, str | None]:
    """The method a change round runs with (agent_schemas.ChangeMethod), and a warning when `auto` had to leave
    same_thing. `both` = examples that were the thing in both years, `at_anchor` = in the year the thing must be in.
    `auto` keeps same_thing whenever it can run (MIN_EXAMPLES in both years) and falls back to new_thing instead of
    refusing: some results over none. A method the agent named is never swapped."""
    a, b = years
    anchor = b if direction == "gained" else a
    if asked == "a_then_b":
        side = "earlier" if direction == "gained" else "later"
        if was is None or was.year != side:
            raise ToolFail(
                ToolStatus.error, f"method a_then_b needs `was` for the {side} year (what the place was instead)",
                f"Pass `was` with was_year='{side}', or use method new_thing.",
            )  # fmt: skip
    if asked in ("new_thing", "a_then_b") or (asked == "auto" and both < MIN_EXAMPLES):
        if at_anchor < MIN_EXAMPLES:
            raise ToolFail(
                ToolStatus.refused, f"only {at_anchor} of {n} examples were the thing in {anchor}",
                f"Find more examples of the thing as it was in {anchor} with find_examples.", Gate.G2,
            )  # fmt: skip
        if asked != "auto":
            return cast("ChangeMethod", asked), None
        return "new_thing", (
            f"only {both} of {n} examples were the thing in both {a} and {b}: ran method new_thing on the "
            f"{at_anchor} that were the thing in {anchor}, with the {anchor} line in both years"
        )
    if both < MIN_EXAMPLES:  # same_thing by name
        raise ToolFail(
            ToolStatus.refused, f"only {both} of {n} examples were the thing in both {a} and {b}",
            f"Use method new_thing ({at_anchor} examples were the thing in {anchor}), or find examples that already "
            f"stood there in {a} with find_examples (Wikidata inception dates, the web).", Gate.G2,
        )  # fmt: skip
    return "same_thing", None


async def change_scan(
    ctx: ToolContext,
    search: Search,
    scope: Scope,
    examples: list[Place],
    labels: list[Label],
    was: Was | None = None,
    refit: ChangeRefit | None = None,
    was_not: list[Was] | None = None,
    method: str = "auto",
    rank: str = "auto",
) -> RoundScan:
    """A change round: the mean of the examples in the year the thing must be in (gained: the later year; lost: the
    earlier one), the "is it the thing" line of each year, then POST /v1/change (the change store). `method`
    (change_method) says which examples count and how the other year is tested: same_thing = the examples that were
    the thing in both years, each year's own line; new_thing = the examples of the anchor year, its line in both
    years; a_then_b = the same examples, no line in the other year (only `was` describes it). The score of a result
    is the change of its thing score between the years; the order is `rank`, else change_rank's. A refine round
    (`refit`, refine.change_fit) swaps the mean for the LR direction fitted in that year on the checked results."""
    assert scope.year_from is not None
    a, b = scope.year_from, scope.year
    direction = scope.direction or "gained"
    anchor = b if direction == "gained" else a
    found = await existed_in(ctx, scope, examples, [a, b])
    at_anchor = found.by_year[anchor]
    how, note = change_method(method, len(found.kept), len(at_anchor), len(examples), was, direction, (a, b))
    used = found.kept if how == "same_thing" else at_anchor
    q = unit_mean([found.vectors[anchor][str(p.id)] for p in used], len(examples))
    fitted = await refit(ctx, search, scope, used, labels, q, anchor) if refit is not None else None
    if fitted is not None:
        q = fitted.direction
    if how == "same_thing":
        line_from, line_to = await change_lines(ctx, scope, np.asarray(q), used, [a, b])
    else:
        (line,) = await change_lines(ctx, scope, np.asarray(q), used, [anchor])
        off = NO_LINE if how == "a_then_b" else line
        line_from, line_to = (off, line) if direction == "gained" else (line, off)
    use_rank = change_rank(ctx.settings.change_rank if rank == "auto" else rank, direction)
    conditions, was_min, was_dropped = [], None, 0
    if was is not None:
        cond, was_min, was_dropped = await was_condition(ctx, scope, was, a if was.year == "earlier" else b)
        conditions.append(cond)
    nots = [await was_condition(ctx, scope, w, a if w.year == "earlier" else b) for w in was_not or []]
    not_conditions = [c for c, _, _ in nots]
    use = conditions + not_conditions

    async def run(scope_id: str | None) -> ChangeResponse:
        req = ChangeRequest(
            vector=q, layer_from=layer_name(scope.resolution_m, a), layer_to=layer_name(scope.resolution_m, b),
            direction=direction, line_from=line_from, line_to=line_to,
            # with a mask id the box reads the mask's regions and ignores these: any one keeps the body valid
            regions=scope_regions(scope)[:1] if scope_id else scope_regions(scope, MAX_CHANGE_REGIONS),
            scope_id=scope_id,
            k_sites=search.potential_results, conditions=use, return_cells=True, rank=use_rank,
        )  # fmt: skip
        return await ctx.search.change(req)

    resp = await scan_in_scope(ctx, scope, run)  # a polygon: only its cells' store rows are read
    not_dropped = False
    if nots and len(resp.sites) < WAS_NOT_MIN_SHARE * search.potential_results:
        use = conditions  # the "was not" conditions may have emptied the map: try without them
        without = await scan_in_scope(ctx, scope, run)
        if len(without.sites) > len(resp.sites):  # more results over fewer (Linus, 10 Nov 2026)
            resp, not_dropped = without, True
    sites = [
        SiteV2(
            site_id=c.site_id, lon=c.lon, lat=c.lat, similarity=c.change, cell_count=c.cell_count, area_m2=c.area_m2,
            region=c.region, bbox=c.bbox, cells=c.cells,  # best cells: matching later rounds, refine's training cells
        )
        for c in resp.sites
    ]  # fmt: skip
    warnings: list[str] = [*fitted.warnings] if fitted else []
    dropped = len(examples) - len(used)
    if note:
        warnings.append(note)
    elif dropped and how == "same_thing":
        more = f" (method new_thing would use {len(at_anchor)})" if len(at_anchor) > len(used) else ""
        warnings.append(f"{dropped} of {len(examples)} examples were not the same thing in {a} and {b}: left out{more}")
    elif dropped:
        warnings.append(f"{dropped} of {len(examples)} examples were not the thing in {anchor}: left out")
    if was_dropped:
        warnings.append(
            f"{was_dropped} examples of {was.handle if was else ''} were not that thing yet in {a}: left out"
        )
    for w, (_, _, w_dropped) in zip(was_not or [], nots, strict=True):
        if w_dropped:
            warnings.append(f"{w_dropped} examples of {w.handle} were not that thing yet in {a}: left out")
    if not_dropped:
        warnings.append(
            f"was_not ({', '.join(w.handle for w in was_not or [])}) left fewer than "
            f"{WAS_NOT_MIN_SHARE:.0%} of {search.potential_results} places: this round ran without it, which found more"
        )
    if resp.stats.exact is False:
        warnings.append("the change store hit its row budget: a narrower area could find more")
    st = resp.stats
    stats = ScanStats(
        layer=st.layer_to, mode="exact" if st.exact else "clusters", regions=st.regions,
        cells_scanned=st.cells_scanned, clusters_probed=0, ms=st.ms, build_id=str(getattr(st, "build_ids", [""])[0]),
        s3_bytes=int(getattr(st, "s3_bytes", 0) or 0),  # hot/cold tiers: change-store rows read from S3
    )  # fmt: skip
    info = ChangeInfo(
        direction=direction, method=how, rank=use_rank, method_asked=method, rank_asked=rank, line_from=line_from,
        line_to=line_to, exact=st.exact, mode=st.mode, examples_both=len(found.kept), examples_dropped=dropped,
        was=was.handle if was else None, was_min=was_min, was_year=was.year if was else None,
        was_not=[w.handle for w in was_not or []], was_not_max=[line for _, line, _ in nots],
        was_not_dropped=not_dropped,
    )  # fmt: skip
    return RoundScan(
        direction=q, sites=sites, stats=stats, warnings=warnings, change=info, example_ids=used,
        lr=fitted.lr if fitted else None, label_count=fitted.label_count if fitted else 0,
    )  # fmt: skip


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


def round_next(n: int, found: int, labelled: int, potential: int, change: ChangeInfo | None) -> str:
    """SearchOut.next: check the round; a change round that found nothing, or far fewer places than asked for, also
    names the other ways to ask (method, rank, `was`), because one of them often finds more."""
    if not found:
        if change is not None:
            return "No places found: try another method, another `was` setup, other examples or a wider scope."
        return "No places found: try other examples, another type or a wider scope."
    nxt = f"Run check on round {n}: {found - labelled} new places to check, {labelled} keep their labels."
    if change is not None and found < WAS_NOT_MIN_SHARE * potential:
        nxt += f" Only {found} of {potential} places: another method or `was` setup may find more."
    return nxt


def current_bias(labels: list[Label]) -> CheckBias:
    """The check bias in use: the one of the search's newest label."""
    return max(labels, key=lambda lab: lab.created_at).bias if labels else CheckBias.none


def round_fingerprint(
    *, type: SearchType, scope_id: UUID, resolution_m: Resolution, potential_results: int,
    example_ids: list[UUID], labels: list[Label], was: str | None = None, how: str | None = None,
) -> str:  # fmt: skip
    """G4: a round is new when it differs in scope, resolution, type, potential results or examples; a change round
    also in its `was` concepts or in the method or rank asked for (`how`); a refine round also when the labels it
    fits on changed (labels and their bias cannot move an initial direction)."""
    body: dict[str, object] = {
        "type": type.value, "scope": str(scope_id), "res": int(resolution_m), "k": potential_results,
        "examples": sorted(str(i) for i in example_ids),
    }  # fmt: skip
    if was:
        body["was"] = was
    if how:
        body["how"] = how
    if type is not SearchType.initial:
        latest = latest_labels(labels).values()
        body["labels"] = sorted(f"{lab.place_id}:{lab.label.value}:{lab.source.value}" for lab in latest)
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:32]


async def was_key(
    store: ChatStore, chat_id: UUID, was: str | None, was_year: str = "earlier", was_not: Sequence[str] = ()
) -> str | None:
    """What a `was` concept (and any `was_not` ones) adds to the fingerprint: the other search, its year, and its
    accepted examples (new examples there make a new round)."""
    if not was and not was_not:
        return None
    searches = {x.handle: x for x in await store.list_searches(chat_id)}

    async def ids(handle: str) -> str:
        other = searches.get(handle)
        return ",".join(sorted(str(p.id) for p in accepted_examples(await store.get_places(other.id)))) if other else ""

    key = f"{was}:{was_year}:{await ids(was)}" if was else ""
    for h in sorted(was_not):
        key += f"|not:{h}:{await ids(h)}"
    return key


async def kept_way(store: ChatStore, search_id: UUID, inp: SearchIn) -> tuple[SearchIn, Round | None]:
    """A refine round refines what the search found last. On a change search that includes the latest change round's
    way of asking: its `was`, `was_year`, `was_not`, `method` and `rank`. A refine call that names none of them gets
    them from that round (returned too, for the note in the output), so a plain `search(type="refine")` does not lose
    the second thing of an "A then B" question. A call that names any of them runs exactly as written."""
    named = inp.was is not None or inp.was_not or inp.method != "auto" or inp.rank != "auto"
    if inp.type is not SearchType.refine or named:
        return inp, None
    last = next((r for r in reversed(await store.list_rounds(search_id)) if r.change is not None), None)
    if last is None or last.change is None:
        return inp, None
    ch = last.change
    kept = inp.model_copy(
        update={
            "was": ch.was, "was_year": ch.was_year or "earlier", "was_not": list(ch.was_not),
            "method": ch.method_asked or "auto", "rank": ch.rank_asked or "auto",
        }
    )  # fmt: skip
    same = (kept.was, kept.was_not, kept.method, kept.rank) == (inp.was, inp.was_not, inp.method, inp.rank)
    return (inp, None) if same else (kept, last)


def kept_note(inp: SearchIn, last: Round) -> str:
    """The line that tells the agent what a plain refine kept (kept_way), so the final message stays true."""
    parts = [f"was={inp.was}" + (" in the later year" if inp.was_year == "later" else "")] if inp.was else []
    parts += [f"was_not={', '.join(inp.was_not)}"] if inp.was_not else []
    parts += [f"method={inp.method}"] if inp.method != "auto" else []
    parts += [f"rank={inp.rank}"] if inp.rank != "auto" else []
    kept = ", ".join(parts)
    return f"refine kept round {last.n}'s way of asking ({kept}); name `was`, `method` or `rank` to change it"


def dropped_note(before: Round, now: ChangeInfo) -> str | None:
    """A round that no longer tests what the round before tested (`was`, `was_not`) says so: its places are a
    different answer, and the final message must not claim the old condition for them."""
    assert before.change is not None
    gone = [before.change.was] if before.change.was and before.change.was != now.was else []
    gone_not = [h for h in before.change.was_not if h not in now.was_not]
    if not gone and not gone_not:
        return None
    parts = [f"were {h} before" for h in gone] + [f"were not {h} before" for h in gone_not]
    return (
        f"round {before.n} tested that the places {' and '.join(parts)}; this round does not, so do not say it of "
        "these places (pass `was` / `was_not` again to keep the test)"
    )


def how_key(method: str = "auto", rank: str = "auto") -> str | None:
    """What a named change method or rank adds to the fingerprint (None for the defaults, so a round saved before
    these inputs existed keeps its fingerprint). The words asked for count, not what `auto` turned into."""
    return None if method == "auto" and rank == "auto" else f"{method}:{rank}"


async def plan_fingerprint(
    store: ChatStore,
    search_id: UUID,
    type: SearchType,
    was: str | None = None,
    was_year: str = "earlier",
    was_not: Sequence[str] = (),
    method: str = "auto",
    rank: str = "auto",
) -> str | None:
    """The fingerprint the next round of this type would get (None without a scope). For the G4 gate."""
    s = await store.get_search(search_id)
    if s is None or s.scope_id is None or s.resolution_m is None:
        return None
    return round_fingerprint(
        type=type, scope_id=s.scope_id, resolution_m=s.resolution_m, potential_results=s.potential_results,
        example_ids=[p.id for p in accepted_examples(await store.get_places(search_id))],
        labels=await store.labels_for_search(search_id), was=await was_key(store, s.chat_id, was, was_year, was_not),
        how=how_key(method, rank),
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
            nxt = "Try again in a moment, or tell the user search is down."
            if e.status == 501:
                nxt = "This kind of search is not available on the search service right now: tell the user."
            fail = ToolFail(ToolStatus.error, str(e)[:200], nxt)
            return await fail_result(ctx, SearchOut, fail, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: SearchIn) -> ToolResult:
        t0 = time.monotonic()
        loaded = await load_search(ctx, inp.search_id)
        search, scope = loaded.search, loaded.scope
        assert scope is not None  # load_search refuses without one
        kept_from: Round | None = None
        if scope.time_kind == "change":
            inp, kept_from = await kept_way(ctx.store, search.id, inp)
        direction_fn = self.directions.get(inp.type)
        if direction_fn is None or (inp.type is SearchType.refine and not ctx.settings.lr_enabled):
            raise ToolFail(ToolStatus.error, f"{inp.type.value} search is not available yet", "Use type=initial.")
        if scope.time_kind == "older_year":
            if inp.type is not SearchType.initial:
                raise ToolFail(
                    ToolStatus.error, f"{inp.type.value} search is not available for older years yet",
                    "Use type=initial; to change the results, change the examples or the check bias.",
                )  # fmt: skip
            direction_fn = older_year_scan
        elif scope.time_kind == "change" and inp.type is SearchType.initial:
            direction_fn = change_scan  # refine: the registered refine function handles change scopes itself
        was: Was | None = None
        if inp.was is not None:
            if scope.time_kind != "change":
                raise ToolFail(ToolStatus.error, "`was` is for change searches", "Leave `was` out.")
            other = (await load_search(ctx, inp.was, need_scope=False)).search
            if other.id == search.id:
                raise ToolFail(ToolStatus.error, "`was` names this search", "Name the search of the other concept.")
            was = Was(other.handle, accepted_examples(await ctx.store.get_places(other.id)), inp.was_year)
            if len(was.examples) < MIN_EXAMPLES:
                raise ToolFail(
                    ToolStatus.refused, f"{other.handle} has {len(was.examples)} accepted examples",
                    f"Collect examples of that concept on {other.handle} with find_examples first.", Gate.G2,
                )  # fmt: skip
            with_was = cast("Callable[..., Awaitable[RoundScan]]", direction_fn)  # change_scan, refine_scan take `was`
            direction_fn = functools.partial(with_was, was=was)
        if inp.was_not:
            if scope.time_kind != "change":
                raise ToolFail(ToolStatus.error, "`was_not` is for change searches", "Leave `was_not` out.")
            nots: list[Was] = []
            for handle in dict.fromkeys(inp.was_not):
                other = (await load_search(ctx, handle, need_scope=False)).search
                if other.id == search.id or other.handle == inp.was:
                    raise ToolFail(
                        ToolStatus.error, f"`was_not` names {other.handle}, which is this search or `was`",
                        "Name the searches of look-alikes the places must not have been.",
                    )  # fmt: skip
                ex = accepted_examples(await ctx.store.get_places(other.id))
                if len(ex) < MIN_EXAMPLES:
                    raise ToolFail(
                        ToolStatus.refused, f"{other.handle} has {len(ex)} accepted examples",
                        f"Collect examples of that concept on {other.handle} with find_examples first.", Gate.G2,
                    )  # fmt: skip
                nots.append(Was(other.handle, ex, "earlier", negate=True))
            with_not = cast("Callable[..., Awaitable[RoundScan]]", direction_fn)  # change_scan, refine_scan
            direction_fn = functools.partial(with_not, was_not=nots)
        if inp.method != "auto" or inp.rank != "auto":
            if scope.time_kind != "change":
                raise ToolFail(
                    ToolStatus.error, "`method` and `rank` are for change searches", "Leave `method` and `rank` out."
                )  # fmt: skip
            with_how = cast("Callable[..., Awaitable[RoundScan]]", direction_fn)  # change_scan, refine_scan
            direction_fn = functools.partial(with_how, method=inp.method, rank=inp.rank)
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
            was=await was_key(ctx.store, ctx.chat_id, inp.was, inp.was_year, inp.was_not),
            how=how_key(inp.method, inp.rank),
        )  # fmt: skip
        same = next((r for r in rounds if r.fingerprint == fp), None)
        if same is not None:
            raise ToolFail(
                ToolStatus.refused, f"identical to round {same.n}",
                "Change something real first: new examples, a differently biased check, the scope, the type, or on a "
                "change search another method, rank or `was`.",
                Gate.G4,
            )  # fmt: skip

        scan = await direction_fn(ctx, search, scope, examples, labels)
        if kept_from is not None:
            scan.warnings.insert(0, kept_note(inp, kept_from))
        before = next((r for r in reversed(rounds) if r.change is not None), None)
        if scan.change is not None and before is not None and before.change is not None:
            gone = dropped_note(before, scan.change)
            scan.warnings += [gone] if gone else []
        used = scan.example_ids if scan.example_ids is not None else examples
        now = datetime.now(UTC)
        matched = _match(scan.sites, places)
        new_places = [_new_place(search.id, s, now) for s, m in zip(scan.sites, matched, strict=True) if m is None]
        await ctx.store.add_places(new_places)
        fresh = iter(new_places)
        place_ids = [m.id if m is not None else next(fresh).id for m in matched]
        n = len(rounds) + 1
        rnd = Round(
            id=new_id(), search_id=search.id, n=n, type=inp.type, message_id=ctx.message_id, scope_id=scope.id,
            resolution_m=scope.resolution_m, year=scope.year, year_from=scope.year_from, change=scan.change,
            potential_results=search.potential_results, direction=scan.direction,
            fingerprint=fp, example_ids=[p.id for p in used], label_count=scan.label_count,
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
        # Only labels of this round's time count (labels_at): a place checked on another year's photos is unchecked.
        when = {r.place_id: check_time(search, rnd, known[r.place_id].origin is PlaceOrigin.example) for r in results}
        latest = labels_at(labels, when)
        items = [result_item(r, known[r.place_id], latest.get(r.place_id)) for r in results]
        tiers = dict(Counter(it.tier for it in items))
        await ctx.events.emit(
            EventType.round,
            RoundData(
                search_id=search.id, round_id=rnd.id, n=n, type=inp.type, resolution_m=scope.resolution_m,
                **round_time(rnd), results=items, tier_counts=tiers, changed=changed,
            ),
        )  # fmt: skip

        labelled = sum(it.check_score is not None for it in items)
        secs = round(time.monotonic() - t0, 2)
        ch = scan.change
        # hot/cold tiers: what the search box read from S3 for the scope's cold regions (extra stats fields)
        s3 = int(getattr(scan.stats, "s3_bytes", 0) or 0)
        slow_mb = round(s3 / 1e6, 1) if s3 else None
        out = SearchOut(
            status=ToolStatus.ok,
            next=round_next(n, len(items), labelled, search.potential_results, ch),
            budget=await ctx.budget(), warnings=scan.warnings, search_id=search.handle, round=n, type=inp.type,
            results=len(items), already_labelled=labelled, cells_in_scope=scan.stats.cells_in_scope,
            cells_scanned=scan.stats.cells_scanned, seconds=secs, slow_storage_mb=slow_mb, changed=changed,
            method=ch.method if ch else None, rank=ch.rank if ch else None,
            examples_used=len(used) if ch else None, examples_both_years=ch.examples_both if ch else None,
            top=[
                TopResult(ref=result_ref(n, it.rank), score=round(it.score, 4), region=it.region, tier=it.tier)
                for it in items[:10]
            ],
        )  # fmt: skip
        log.info(
            "v2 search round",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "round": n,
                   "type": inp.type.value, "results": len(items), "labelled": labelled, "seconds": secs,
                   "method": ch.method if ch else None, "rank": ch.rank if ch else None},
        )  # fmt: skip
        kind = f"{inp.type.value}, change by {ch.method}" if ch and ch.method else inp.type.value
        kind += f", was {ch.was}" if ch and ch.was else ""
        summary = (
            f"{search.handle} round {n} ({kind}): {len(items)} places, {labelled} already labelled, "
            f"{(scan.stats.cells_scanned or 0) / 1e6:.1f} M cells in {secs:.1f} s"
            + (f" ({slow_mb:,.0f} MB from slower storage)" if slow_mb else "")
        )
        return ToolResult(output=out, summary=summary, search_id=search.id)
