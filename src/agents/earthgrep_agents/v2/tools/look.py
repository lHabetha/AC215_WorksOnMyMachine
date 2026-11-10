"""The `look` tool: the agent sees places' images itself, and may set its own label from what it saw.

Haiku checks every place on one outlined image; the orchestrator (a vision model too) saw none of them, so it could not
answer "what is this?" or notice a wrong check. `look` fetches each place's image through ctx.images, the checker's
chip pipeline (the same imagery router and rate-limit cooldown: NAIP, orthophotos, CBERS, Esri, then Sentinel-2),
sized to the place itself rather than the concept's typical size and at chip_px_wide pixels, so it is usually sharper
than the chip Haiku saw. The images go back as image blocks in the tool_result (ToolResult.blocks), each after a
caption with its ref, source, metres per pixel and date. At most LOOK_PER_CALL places per call and
min(settings.max_images, settings.look_max_images) images per message. The photos are of the year the check looks at
(checking.check_time), or of `year`; a change round's result comes as two images, before and after.

`relabel` writes the agent's own Label (source=agent) for places it looked at in this message (ctx.seen). It counts
over Haiku's (earthgrep.chats.latest_labels; per time: checking.labels_at), so refine, show and find_feedback use
it, and a later check of the same time keeps it.
Each relabel streams a check_result event and the round event again, so the app's list and map follow. The final
message says that the agent overrode the image check (system prompt, `next`).

look is not gated by G5: it reads, and a relabel rests on the agent's own image of the place from this message.
"""

import asyncio
import base64
import math
from collections import Counter
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from earthgrep.agent_schemas import (
    YEAR,
    CheckBias,
    CheckLabel,
    CheckResultData,
    EventType,
    Label,
    LabelSource,
    Place,
    PlaceOrigin,
    Round,
    RoundData,
    Search,
    ToolStatus,
    new_id,
    tier_of,
)
from earthgrep.runlog import get_logger
from earthgrep_agents.backends import ChipUnavailable, ToolError
from earthgrep_agents.chips import CHIP_MAX_M, CHIP_MIN_M, SOURCE_NAMES, image_type, source_name
from earthgrep_agents.v2.api import CheckItem, Sight, ToolContext, ToolResult
from earthgrep_agents.v2.checker import _extent_m
from earthgrep_agents.v2.prompting import prompt_version
from earthgrep_agents.v2.schemas import Looked, LookIn, LookLabel, LookOut, Relabelled
from earthgrep_agents.v2.tools.checking import CheckTime, check_time, chip_url, labels_at
from earthgrep_agents.v2.tools.common import ToolFail, example_refs, fail_result, load_search, resolve_refs, round_time
from earthgrep_agents.v2.tools.search import result_item

log = get_logger("agents")
LOOK_MIN_M = 300.0  # narrowest default image: a small place still shows its surroundings
YES = (CheckLabel.sure_yes, CheckLabel.likely_yes)
Side = Literal["before", "after"]


def look_width(place: Place, size_m: int | None) -> float:
    """Image width in metres: the agent's size_m, else 1.6 x the place's outline (at least LOOK_MIN_M), else from its
    area, else 600 m; within imagery_chip's 200-4,000 m. Unlike the check chip, not widened to the concept's size."""
    if size_m:
        w = float(size_m)
    elif (ext := _extent_m(place.geometry, place.lat)) is not None:
        w = max(ext * 1.6, LOOK_MIN_M)
    elif place.area_m2:
        w = max(math.sqrt(place.area_m2) * 1.6, LOOK_MIN_M)
    else:
        w = 600.0
    return min(max(w, CHIP_MIN_M), CHIP_MAX_M)


def m_per_px(chip: dict[str, Any]) -> float | None:
    gsd = chip.get("effective_gsd_m") or chip.get("native_gsd_m") or chip.get("gsd_m")
    return round(float(gsd), 2) if gsd else None


def caption(n: int, ref: str, looked: Looked) -> str:
    src = source_name(looked.source, looked.captured)
    if looked.side:
        ref = f"{ref} ({looked.side}, {looked.year})"
    line = f"Image {n}: {ref} · {src} · {looked.m_per_px:g} m per pixel" if looked.m_per_px else f"Image {n}: {ref}"
    line += f" · {looked.size_m:.0f} m wide" if looked.size_m else ""
    line += f" · taken {looked.captured}" if looked.captured else ""
    return line + ". North is up; the place is outlined in yellow (a ring marks a point)."


def look_time(inp: LookIn, search: Search, rounds: list[Round], place: Place, ref: str) -> CheckTime:
    """The time a ref is looked at: `year` if given, else its own round's (r2.15: round 2), else the latest round's
    (check_time)."""
    if inp.year is not None:
        return CheckTime(None if inp.year == YEAR else inp.year)
    by_n = {r.n: r for r in rounds}
    rnd = by_n.get(int(ref[1:].split(".", 1)[0])) if ref.startswith("r") else None
    return check_time(search, rnd or (rounds[-1] if rounds else None), place.origin is PlaceOrigin.example)


class LookTool:
    name = "look"
    input_model = LookIn
    output_model = LookOut

    async def run(self, ctx: ToolContext, inp: LookIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, LookOut, f, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: LookIn) -> ToolResult:
        if not inp.places and not inp.relabel:
            raise ToolFail(ToolStatus.error, "nothing to do", "Give refs in `places` to look at, or `relabel`.")
        search = (await load_search(ctx, inp.search_id, need_scope=False)).search
        places = {p.id: p for p in await ctx.store.get_places(search.id)}
        rounds = await ctx.store.list_rounds(search.id)
        ranks = {r.n: {x.rank: x.place_id for x in await ctx.store.results_for_round(r.id)} for r in rounds}
        examples = example_refs(list(places.values()))
        asked = [*inp.places, *(r.ref for r in inp.relabel)]
        resolve_refs(asked, examples, ranks)  # every unknown ref in one error
        refs = {ref: resolve_refs([ref], examples, ranks)[0] for ref in asked}
        unseen = [r.ref for r in inp.relabel if refs[r.ref] not in ctx.seen]
        if unseen:
            raise ToolFail(
                ToolStatus.refused, f"not looked at in this message: {', '.join(unseen[:5])}",
                "Call look with these refs in `places` first; relabel only what you have seen yourself.",
            )  # fmt: skip
        # The labels of the time each ref is looked at (or, for a relabel, was seen in): labels_at.
        when = {refs[r]: look_time(inp, search, rounds, places[refs[r]], r) for r in inp.places}
        when |= {refs[r.ref]: CheckTime(s.year, s.year_from, s.direction) for r in inp.relabel
                 if (s := ctx.seen.get(refs[r.ref])) is not None}  # fmt: skip
        labels = labels_at(await ctx.store.labels_for_search(search.id), when)
        warnings: list[str] = []
        relabelled = await self._relabel(ctx, search, inp.relabel, refs, places, rounds, labels)
        looked, blocks = await self._look(ctx, inp, refs, places, labels, warnings, search, rounds)
        left = self._cap(ctx) - ctx.look_images
        images = sum(lk.image is not None for lk in looked)
        if inp.places and not images and not relabelled:
            status, nxt = ToolStatus.error, "No image came: answer from the check's reason and say you could not look."
        elif relabelled:
            status = ToolStatus.ok
            what = ", ".join(f"{r.ref} ({r.was.value} -> {r.now.value})" for r in relabelled)
            nxt = (
                f"Say in the final message that you overrode the image check on {what} and why; call show if the "
                "map should reflect it."
            )
        else:
            status = ToolStatus.ok
            nxt = (
                "Say what you see and on which image (source, m per pixel); if a label is wrong, call look again "
                "with `relabel`."
            )
        out = LookOut(
            status=status, next=nxt[:300], budget=await ctx.budget(), warnings=warnings, search_id=search.handle,
            looked=looked, relabelled=relabelled, images_left=max(0, left),
        )  # fmt: skip
        log.info(
            "v2 look",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "images": images,
                   "sources": dict(Counter(lk.source or "none" for lk in looked)), "relabelled": len(relabelled),
                   "images_used": ctx.look_images},
        )  # fmt: skip
        parts = [f"looked at {lk.ref} ({lk.source or 'no image'}" + (f" {lk.m_per_px:g} m)" if lk.m_per_px else ")")
                 for lk in looked]  # fmt: skip
        parts += [f"relabelled {r.ref} {r.was.value} -> {r.now.value}" for r in relabelled]
        return ToolResult(output=out, summary=f"{search.handle}: " + "; ".join(parts)[:180], search_id=search.id,
                          blocks=blocks)  # fmt: skip

    @staticmethod
    def _cap(ctx: ToolContext) -> int:
        return min(ctx.settings.max_images, ctx.settings.look_max_images)

    async def _look(
        self, ctx: ToolContext, inp: LookIn, refs: dict[str, UUID], places: dict[UUID, Place],
        labels: dict[UUID, Label], warnings: list[str], search: Search, rounds: list[Round],
    ) -> tuple[list[Looked], list[dict[str, Any]]]:  # fmt: skip
        """Fetches the images (at most what the message has left) and builds the caption + image blocks."""

        def years(ref: str) -> list[tuple[Side | None, int | None]]:
            """(side, year) per image of the ref: `year` if given, a change round's before/after pair, else the year
            its check looks at (check_time)."""
            if inp.year is not None:
                return [(None, inp.year)]
            when = look_time(inp, search, rounds, places[refs[ref]], ref)
            if when.year_from is not None:
                return [("before", when.year_from), ("after", when.year)]
            return [(None, when.year)]

        jobs = [(ref, side, y) for ref in dict.fromkeys(inp.places) for side, y in years(ref)]
        left = max(0, self._cap(ctx) - ctx.look_images)
        if len(jobs) > left:
            gone = list(dict.fromkeys(r for r, _, _ in jobs[left:]))
            warnings.append(f"only {left} look images left in this message: {', '.join(gone)} not shown")
        px = ctx.settings.chip_px_wide

        async def one(ref: str, side: Side | None, year: int | None) -> tuple[Looked, bytes | None, Sight | None]:
            p = places[refs[ref]]
            when = look_time(inp, search, rounds, p, ref)
            lab = labels.get(p.id)
            base = Looked(
                ref=ref, lon=round(p.lon, 5), lat=round(p.lat, 5), tier=tier_of(lab.label if lab else None),
                label_by=lab.source.value if lab else None, reason=lab.reason if lab else None, side=side, year=year,
            )  # fmt: skip
            if ctx.images is None:
                return base.model_copy(update={"error": "images are not available on this server"}), None, None
            size = look_width(p, inp.size_m)
            item = CheckItem(place_id=p.id, lon=p.lon, lat=p.lat, geometry=p.geometry)
            try:
                chip = await (
                    ctx.images.chip(item, size, px) if year is None else ctx.images.chip(item, size, px, year)
                )
            except (ChipUnavailable, ToolError) as e:
                return base.model_copy(update={"error": str(e)[:200], "size_m": size}), None, None
            captured = chip.get("captured")
            got = base.model_copy(
                update={"source": chip.get("source"), "m_per_px": m_per_px(chip), "size_m": size,
                        "captured": str(captured)[:7] if captured else None},
            )  # fmt: skip
            return (
                got,
                chip["image_bytes"],
                Sight(chip_id=chip.get("chip_id"), source=got.source, m_per_px=got.m_per_px, **when._asdict()),
            )

        later = [Looked(ref=r, lon=round(places[refs[r]].lon, 5), lat=round(places[refs[r]].lat, 5), side=side,
                        year=y, error="no look images left in this message") for r, side, y in jobs[left:]]  # fmt: skip
        got = list(await asyncio.gather(*(one(*j) for j in jobs[:left])))
        looked: list[Looked] = []
        blocks: list[dict[str, Any]] = []
        for lk, data, sight in got:
            if data is not None and sight is not None:
                ctx.seen[refs[lk.ref]] = sight  # a pair: the after image (the later one) is what a relabel rests on
                ctx.look_images += 1
                lk.image = len(blocks) // 2 + 1
                blocks.append({"type": "text", "text": caption(lk.image, lk.ref, lk)})
                blocks.append(
                    {"type": "image", "source": {"type": "base64", "media_type": image_type(data),
                                                 "data": base64.b64encode(data).decode()}}
                )  # fmt: skip
            looked.append(lk)
        return looked + later, blocks

    async def _relabel(
        self, ctx: ToolContext, search: Search, todo: list[LookLabel], refs: dict[str, UUID],
        places: dict[UUID, Place], rounds: list[Round], labels: dict[UUID, Label],
    ) -> list[Relabelled]:  # fmt: skip
        """The agent's own labels (source=agent), the check_result events and the touched rounds' events again."""
        if not todo:
            return []
        now = datetime.now(UTC)
        by_n = {r.n: r for r in rounds}
        rows: list[Label] = []
        out: list[Relabelled] = []
        touched: set[int] = set()
        for r in {r.ref: r for r in todo}.values():  # the last word per ref
            pid, sight = refs[r.ref], ctx.seen[refs[r.ref]]
            n = int(r.ref[1:].split(".", 1)[0]) if r.ref.startswith("r") else None
            rnd = by_n.get(n) if n else None
            src = SOURCE_NAMES.get(sight.source or "", sight.source or "image")
            img = f"{src}, {sight.m_per_px:g} m per pixel" if sight.m_per_px else src
            was = labels.get(pid)
            lab = Label(
                id=new_id(), search_id=search.id, place_id=pid, label=r.label, score=r.label.score,
                source=LabelSource.agent, reason=f"Agent looked ({img}): {r.reason}"[:300], bias=CheckBias.none,
                prompt_version=prompt_version(), chip_id=sight.chip_id, round_id=rnd.id if rnd else None,
                message_id=ctx.message_id, lon=places[pid].lon, lat=places[pid].lat, created_at=now,
                year=sight.year or YEAR, year_from=sight.year_from, direction=sight.direction,
            )  # fmt: skip
            rows.append(lab)
            out.append(Relabelled(ref=r.ref, was=tier_of(was.label if was else None), now=r.label,
                                  was_by=was.source.value if was else None))  # fmt: skip
            if rnd is not None:
                touched.add(rnd.n)
        await ctx.store.add_labels(rows)
        for lab in rows:
            p = places[lab.place_id]
            if p.origin is PlaceOrigin.example:
                await ctx.store.update_place(p.id, accepted=lab.label in YES)
            sight = ctx.seen[p.id]
            await ctx.events.emit(
                EventType.check_result,
                CheckResultData(
                    search_id=search.id, place_id=p.id, round_id=lab.round_id, label=lab.label, score=lab.score,
                    reason=lab.reason, chip_id=sight.chip_id, chip_url=chip_url(sight.chip_id),
                    image_source=sight.source, image_gsd_m=sight.m_per_px,
                ),
            )  # fmt: skip
        fresh = await ctx.store.labels_for_search(search.id)
        for n in sorted(touched):
            r = by_n[n]
            at = {pid: check_time(search, r, p.origin is PlaceOrigin.example) for pid, p in places.items()}
            await self._round_event(ctx, search, r, places, labels_at(fresh, at))
        log.info(
            "v2 relabel",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id),
                   "changes": [f"{r.ref}:{r.was.value}->{r.now.value}" for r in out]},
        )  # fmt: skip
        return out

    @staticmethod
    async def _round_event(
        ctx: ToolContext, search: Search, rnd: Round, places: dict[UUID, Place], labels: dict[UUID, Label]
    ) -> None:
        """The round with its tiers again (as after a check), so the app's list follows the new labels."""
        results = await ctx.store.results_for_round(rnd.id)
        items = [result_item(r, places[r.place_id], labels.get(r.place_id)) for r in results if r.place_id in places]
        scope = await ctx.store.get_scope(rnd.scope_id)
        await ctx.events.emit(
            EventType.round,
            RoundData(
                search_id=search.id, round_id=rnd.id, n=rnd.n, type=rnd.type,
                resolution_m=scope.resolution_m if scope else rnd.resolution_m, results=items, **round_time(rnd),
                tier_counts=dict(Counter(it.tier for it in items)),
            ),
        )  # fmt: skip
