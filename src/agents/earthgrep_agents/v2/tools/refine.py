"""The refine direction of the `search` tool (P36, refine half): anchored LR on the search box (POST /v1/lr).

`refine_scan` is the DirectionFn registered as `SearchTool(directions={SearchType.refine: refine_scan})`. It turns
the search's examples and labels into LR training places (01-final-proposal "LR: the first version"):

- accepted examples: up to 20 cells of each, closest to its own average (POST /v1/vectors return_cells); yes, weight 1
- checked result places: their best <= 10 cells; class = sign of the score, weight = |score| (sure 1, likely 0.5),
  a user's mark counts double; unsure left out. The latest label per place counts (a user's mark beats Haiku's).
- background: the box draws it (the same seed every round of a search), weak no.

The anchor m is the initial direction (`example_mean`). The box fits, scans with the LR rule and returns the places and
the 65-number direction; only that and LrInfo are saved with the round.

A change search refines too (Linus, 6 Nov 2026: look-alikes such as fallow farmland stayed in change results). The
fit runs in the anchor year (gained: the later year, lost: the earlier one) on the examples the round's method uses
(change_scan) and the results checked on this before/after pair, fit only (`scan=False`); its 64-number direction
w + gamma*m replaces the examples' mean in the change query, with the lines set from the examples again.
A no on a change result is mostly a look-alike: the change store only returns places below the line in the other
year, so few "it was already there" places reach the fit.
"""

import numpy as np

from earthgrep.agent_schemas import (
    LR_BACKGROUND_CELLS,
    LR_EXAMPLE_CELLS,
    MAX_BEST_CELLS,
    MIN_EXAMPLES,
    THIN_NEGATIVES,
    YEAR,
    Gate,
    Label,
    LabelSource,
    LrInfo,
    Place,
    PlaceOrigin,
    Scope,
    Search,
    ToolStatus,
    layer_name,
)
from earthgrep.chats import latest_labels
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import (
    BackgroundSpec,
    LabelledPlace,
    LrRequest,
    LrResponse,
    Regularization,
    VectorsCellsRequest,
)
from earthgrep_agents.v2.api import ToolContext
from earthgrep_agents.v2.tools.checking import CheckTime, label_time, same_time
from earthgrep_agents.v2.tools.common import ToolFail, scan_in_scope
from earthgrep_agents.v2.tools.search import (
    ChangeFit,
    RoundScan,
    Was,
    change_scan,
    copied_from,
    example_items,
    example_mean,
    item_place,
)

log = get_logger("agents")

USER_MARK_WEIGHT = 2.0  # same as earthgrep.lr (03-long-version: user marks count double)
REMOTE_BACKGROUND_CELLS = 2_000  # an older year's layer is read from S3: a smaller background keeps the fit in time


async def example_places(
    ctx: ToolContext, scope: Scope, examples: list[Place], year: int | None = None
) -> list[LabelledPlace]:
    """Each accepted example's training cells: outlines up to 20 closest to their mean, points the cell under them,
    an example taken from an earlier result the cells under its best cells (example_items). In `year` (default the
    scope's year)."""
    points, polygons = example_items(examples)
    req = VectorsCellsRequest(
        points=points,
        polygons=polygons,
        layer=layer_name(scope.resolution_m, year or scope.year),
        return_cells=True,
        cells_per_item=LR_EXAMPLE_CELLS,
    )
    resp = await ctx.search.vector_cells(req)
    cells: dict[str, list[int]] = {}
    for it in resp.get("items", []):
        if it.get("valid"):
            ids = cells.setdefault(item_place(str(it["id"])), [])
            ids += [int(c["cell_id"]) for c in it.get("cells") or [] if int(c["cell_id"]) not in ids]
    return [
        LabelledPlace(cell_ids=ids[:LR_EXAMPLE_CELLS], y=1, weight=1.0, place_id=pid)
        for pid, ids in cells.items()
        if ids
    ]


def checked_places(places: list[Place], labels: list[Label]) -> list[LabelledPlace]:
    """Result places with a yes or no label (unsure and unchecked left out), with their best cells. A result that is
    already an example (taken from this search's results) counts once, as the example."""
    copied = {c for p in places if (c := copied_from(p)) is not None}
    by_id = {p.id: p for p in places if p.origin is PlaceOrigin.result and p.id not in copied}
    out = []
    for pid, lab in latest_labels(labels).items():
        p = by_id.get(pid)
        if p is None or not p.best_cells or lab.score == 0:
            continue
        weight = abs(lab.score) * (USER_MARK_WEIGHT if lab.source is LabelSource.user else 1.0)
        out.append(
            LabelledPlace(
                cell_ids=[c.cell_id for c in p.best_cells[:MAX_BEST_CELLS]],
                y=1 if lab.score > 0 else -1,
                weight=min(weight, 2.0),
                place_id=str(pid),
            )
        )
    return out


def lr_info(resp: LrResponse, neg: int, checked: bool) -> tuple[LrInfo, list[str]]:
    """The round's LrInfo and the thin-negatives warning."""
    extra = resp.fit.model_extra or {}
    thin = bool(extra.get("thin_negatives", neg < THIN_NEGATIVES))
    warnings = []
    if thin:
        warnings.append(
            f"Only {neg} checked no places: LR leans on random background cells. Checking more results helps."
        )
    lr = LrInfo(
        gamma=resp.fit.gamma, c=resp.fit.c, positives=resp.fit.positives, negatives=resp.fit.negatives,
        background=resp.fit.background, thin_negatives=thin, forced=not checked, cv_auc=resp.fit.cv_auc,
        ms_fit=resp.timings.fit_ms, ms_scan=resp.timings.scan_ms,
    )  # fmt: skip
    return lr, warnings


def need_yes(pos: int) -> None:
    if pos < MIN_EXAMPLES:
        raise ToolFail(
            ToolStatus.refused, f"{pos} yes places (examples and checked results), refine needs {MIN_EXAMPLES}",
            "Collect more examples with find_examples, or check more results.", Gate.G3,
        )  # fmt: skip


async def change_fit(
    ctx: ToolContext, search: Search, scope: Scope, examples: list[Place], labels: list[Label], q: list[float],
    year: int,
) -> ChangeFit:  # fmt: skip
    """The LR direction of a change refine round (module doc): fit only, in the anchor `year`, on `examples` (those
    the round's method uses) and the results checked on this search's before/after pair."""
    assert scope.year_from is not None
    now = CheckTime(scope.year, scope.year_from, scope.direction or "gained")
    checked = checked_places(
        await ctx.store.get_places(search.id), [lab for lab in labels if same_time(label_time(lab), now)]
    )
    ex = await example_places(ctx, scope, examples, year)
    neg = sum(p.y == -1 for p in checked)
    need_yes(len(ex) + sum(p.y == 1 for p in checked))
    n_bg = LR_BACKGROUND_CELLS if year == YEAR else REMOTE_BACKGROUND_CELLS  # only the newest year is on local disk

    async def fit(scope_id: str | None) -> LrResponse:
        req = LrRequest(
            regions=scope.regions or ["US"], scope_id=scope_id, layer=layer_name(scope.resolution_m, year),
            anchor=q, places=ex + checked, background=BackgroundSpec(n=n_bg, seed=search.id.int % 2**31),
            regularization=Regularization(cv=True), k_sites=1, return_cells=False, scan=False,
        )  # fmt: skip
        return await ctx.search.lr(req)

    resp = await scan_in_scope(ctx, scope, fit)
    lr, warnings = lr_info(resp, neg, bool(checked))
    w = np.asarray(resp.direction[:64], np.float64)
    if not np.linalg.norm(w) > 0:
        raise ToolFail(ToolStatus.error, "the LR fit gave no direction", "Use type=initial.")
    direction = (w / np.linalg.norm(w)).round(6).tolist()
    log.info(
        "v2 change refine",
        extra={"run_id": ctx.run_id, "search": str(search.id), "year": year, "examples": len(ex),
               "checked": len(checked), "negatives": neg, "ms_total": resp.timings.total_ms,
               "anchor_cos": float(np.dot(q, direction))},
    )  # fmt: skip
    return ChangeFit(direction=direction, lr=lr, label_count=len(ex) + len(checked), warnings=warnings)


async def refine_scan(
    ctx: ToolContext, search: Search, scope: Scope, examples: list[Place], labels: list[Label],
    was: Was | None = None, was_not: list[Was] | None = None, method: str = "auto", rank: str = "auto",
) -> RoundScan:  # fmt: skip
    if scope.time_kind == "change":
        return await change_scan(
            ctx, search, scope, examples, labels, was=was, refit=change_fit, was_not=was_not, method=method, rank=rank
        )
    checked = checked_places(await ctx.store.get_places(search.id), labels)
    ex = await example_places(ctx, scope, examples) if examples else []
    pos = len(ex) + sum(p.y == 1 for p in checked)
    neg = sum(p.y == -1 for p in checked)
    need_yes(pos)
    anchor = await example_mean(ctx, scope, examples)

    async def scan(scope_id: str | None) -> LrResponse:
        req = LrRequest(
            regions=scope.regions or ["US"], scope_id=scope_id, layer=layer_name(scope.resolution_m),
            anchor=anchor, places=ex + checked, background=BackgroundSpec(seed=search.id.int % 2**31),
            regularization=Regularization(cv=True), k_sites=search.potential_results, return_cells=True,
        )  # fmt: skip
        return await ctx.search.lr(req)

    resp = await scan_in_scope(ctx, scope, scan)
    lr, warnings = lr_info(resp, neg, bool(checked))
    log.info(
        "v2 refine",
        extra={"run_id": ctx.run_id, "search": str(search.id), "examples": len(ex), "checked": len(checked),
               "negatives": neg, "sites": len(resp.sites), "ms_total": resp.timings.total_ms,
               "anchor_cos": float(np.dot(anchor, resp.direction[:64]) / (np.linalg.norm(resp.direction[:64]) or 1))},
    )  # fmt: skip
    return RoundScan(
        direction=resp.direction, sites=resp.sites, stats=resp.stats, lr=lr, label_count=len(ex) + len(checked),
        warnings=warnings,
    )  # fmt: skip
