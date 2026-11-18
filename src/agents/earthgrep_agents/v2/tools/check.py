"""The `check` tool (P33): Haiku scores places from -1 to +1, then code compares found with expected.

Targets: `results` (every potential result of a round, default the latest), `examples` (the search's examples;
accepted = sure or likely yes) or `places` (refs e7 / r2.15). A place this search already checked keeps its label,
unless `recheck` or a bias other than the one it was checked with (a bias change re-checks the labels that feed LR,
so LR never mixes answers to different questions). A label the agent set itself after looking (tool look) is always
kept: it counts over Haiku's anyway. `features` rewrites the card's features for this check only.

For results, code then reports found (sure + likely yes) against the expected count, the yes-rate by rank band and
the most common "instead" answers, and picks a diagnosis with a suggested next step (`diagnose`, thresholds from
03-long-version "check"). Refine is always offered in `next`. The round's diagnosis and check bias are stored and
the round event is sent again with tiers. A running check always finishes (also past G7 or after Stop).
"""

import time
from collections import Counter
from uuid import UUID

from earthgrep.agent_schemas import (
    THIN_NEGATIVES,
    CheckBias,
    CheckLabel,
    Diagnosis,
    EventType,
    Label,
    LabelSource,
    Place,
    PlaceOrigin,
    Round,
    RoundData,
    Search,
    Seen,
    Tier,
    ToolStatus,
)
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import CheckIn, CheckOut, Instead, RankBand
from earthgrep_agents.v2.tools.checking import CheckTime, check_places, check_time, coarse_note, labels_at
from earthgrep_agents.v2.tools.common import ToolFail, example_refs, fail_result, load_search, resolve_refs, round_time
from earthgrep_agents.v2.tools.search import result_item

log = get_logger("agents")
YES = (CheckLabel.sure_yes, CheckLabel.likely_yes)
BANDS = ((1, 10), (11, 20), (21, 50), (51, 100), (101, 250), (251, 500))
IMAGERY_SHARE = 0.4  # >= 40 % capped or not visible
WRONG_EXAMPLES_YES = 0.2  # < 20 % yes in the top 20
LOOK_ALIKE_SHARE = 0.4  # one "instead" >= 40 % of the negatives ...
LOOK_ALIKE_MIN = 5  # ... of at least this many negatives
MORE_FACTOR = 2.0  # found >= 2 x expected
ON_TARGET_TOP10 = 0.6  # top 10 mostly yes ...
ON_TARGET_RATIO = (0.6, 1.5)  # ... and found within this share of expected
# A change round whose check came out poor has more ways to ask again than a one-year round (search doc).
CHANGE_RETRY = (Diagnosis.wrong_examples, Diagnosis.ranking)
CHANGE_HINT = " On a change search, another method, rank or `was` is a cheap second try before new examples."
NEXT = {
    Diagnosis.on_target: "Results match the expectation: show them (or refine if the user wants more).",
    Diagnosis.ranking: "Yes at the top but it falls off early: search(type='refine') to rerank with these labels.",
    Diagnosis.look_alike: "Many results are the same look-alike: search(type='refine') learns it from these labels.",
    Diagnosis.wrong_examples: "Few yes even at the top: go back to find_examples (other tags, Wikidata, web); "
    "refine on these labels will not fix the examples.",
    Diagnosis.more_than_expected: "Far more found than expected: re-check with bias='strict', or accept the higher "
    "count; refine is possible too.",
    Diagnosis.imagery: "Images are too coarse here to be sure: show the results and tell the user why; refine is "
    "possible too.",
}


def bands(ranked: list[tuple[int, Label | None]]) -> list[RankBand]:
    out = []
    for lo, hi in BANDS:
        labs = [lab for r, lab in ranked if lo <= r <= hi and lab is not None]
        if labs:
            yes = sum(lab.label in YES for lab in labs)
            out.append(RankBand(ranks=f"{lo}-{hi}", checked=len(labs), yes_rate=round(yes / len(labs), 2)))
    return out


def _yes_rate(ranked: list[tuple[int, Label | None]], top: int) -> float | None:
    labs = [lab for r, lab in ranked if r <= top and lab is not None]
    return sum(lab.label in YES for lab in labs) / len(labs) if labs else None


def diagnose(ranked: list[tuple[int, Label | None]], expected: int | None) -> tuple[Diagnosis, list[Instead]]:
    """The round's diagnosis from its labelled results (rank, label) and the expected count, plus the top "instead"
    answers. Order: imagery, wrong examples, look-alike, more than expected, on target, else ranking."""
    labs = [lab for _, lab in ranked if lab is not None]
    neg = [lab for lab in labs if lab.score <= -0.5]
    instead = Counter((lab.instead or "").strip().lower() for lab in neg if lab.instead)
    top = [Instead(what=w, count=c) for w, c in instead.most_common(5)]
    found = sum(lab.label in YES for lab in labs)
    coarse = sum(image_capped(lab) for lab in labs)
    top10, top20 = _yes_rate(ranked, 10), _yes_rate(ranked, 20)
    if labs and coarse / len(labs) >= IMAGERY_SHARE:
        return Diagnosis.imagery, top
    if top20 is not None and top20 < WRONG_EXAMPLES_YES:
        return Diagnosis.wrong_examples, top
    if len(neg) >= LOOK_ALIKE_MIN and top and top[0].count / len(neg) >= LOOK_ALIKE_SHARE:
        return Diagnosis.look_alike, top
    if expected and found >= MORE_FACTOR * expected:
        return Diagnosis.more_than_expected, top
    near = expected is None or ON_TARGET_RATIO[0] * expected <= found <= ON_TARGET_RATIO[1] * expected
    if near and (top10 or 0) >= ON_TARGET_TOP10:
        return Diagnosis.on_target, top
    return Diagnosis.ranking, top


IMAGE_CAPS = ("image too coarse", "partial image", "not visible")  # cap_label's reasons that are about sharpness


def image_capped(lab: Label) -> bool:
    """The image was too coarse or partial to be sure (not an old photo, a missing pair image or a lenient example)."""
    parts = (lab.cap_reason or "").split("; ")
    return lab.seen is Seen.not_visible or any(p.startswith(IMAGE_CAPS) for p in parts)


class CheckTool:
    name = "check"
    input_model = CheckIn
    output_model = CheckOut

    async def run(self, ctx: ToolContext, inp: CheckIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, CheckOut, f, search_id=inp.search_id)

    async def _targets(
        self, ctx: ToolContext, search: Search, inp: CheckIn, own: dict[UUID, Round]
    ) -> tuple[list[Place], Round | None]:
        """The places to check and the round checked (None for examples and refs). `own` gets each result ref's
        own round (r2.15: round 2), whose time it is checked in, as look does."""
        rounds = await ctx.store.list_rounds(search.id)
        places = await ctx.store.get_places(search.id)
        if inp.target == "examples":
            ex = [p for p in places if p.origin is PlaceOrigin.example]
            if not ex:
                raise ToolFail(ToolStatus.refused, "no examples yet", f"Call find_examples for {search.handle}.")
            return ex, None
        if inp.target == "places":
            if not inp.places:
                raise ToolFail(ToolStatus.error, "no places given", "Give refs like e7 or r2.15 in `places`.")
            ranks = {r.n: {x.rank: x.place_id for x in await ctx.store.results_for_round(r.id)} for r in rounds}
            ids = set(resolve_refs(inp.places, example_refs(places), ranks))
            by_n = {r.n: r for r in rounds}
            for ref in inp.places:
                if ref.startswith("r") and (r := by_n.get(int(ref[1:].split(".", 1)[0]))) is not None:
                    own |= dict.fromkeys(resolve_refs([ref], {}, ranks), r)
            return [p for p in places if p.id in ids], None
        rnd = next((r for r in rounds if r.n == inp.round), None) if inp.round else (rounds[-1] if rounds else None)
        if rnd is None:
            what = f"no round {inp.round}" if inp.round else "no round yet"
            raise ToolFail(ToolStatus.refused, what, f"Run search on {search.handle} first.")
        res = await ctx.store.results_for_round(rnd.id)
        by_id = {p.id: p for p in places}
        return [by_id[r.place_id] for r in sorted(res, key=lambda r: r.rank) if r.place_id in by_id], rnd

    async def _run(self, ctx: ToolContext, inp: CheckIn) -> ToolResult:
        t0 = time.monotonic()
        loaded = await load_search(ctx, inp.search_id)
        search = loaded.search
        if search.concept_card is None:
            raise ToolFail(ToolStatus.error, "the search has no concept card", "Call set_scope with a concept_card.")
        card = search.concept_card
        if inp.features:
            card = card.model_copy(update={"features": inp.features})
        if inp.bias is CheckBias.exclude and not inp.exclude:
            raise ToolFail(ToolStatus.error, "bias=exclude needs `exclude`", "Name the look-alikes to exclude.")
        own: dict[UUID, Round] = {}
        targets, rnd = await self._targets(ctx, search, inp, own)
        # The time each place is checked in (check_time): a result ref in its own round's, the rest (examples) in the
        # latest round's. Only labels of that time count (labels_at): a label of another year is checked again.
        latest = rnd or ((await ctx.store.list_rounds(search.id)) or [None])[-1]
        when = {
            p.id: check_time(search, own.get(p.id, latest), example=p.origin is PlaceOrigin.example) for p in targets
        }
        before = labels_at(await ctx.store.labels_for_search(search.id), when)

        def keep(p: Place) -> bool:  # the agent's own label (tool look) counts over any new Haiku label: no re-check
            lab = before.get(p.id)
            if lab is not None and lab.source is LabelSource.agent:
                return True
            return lab is not None and not inp.recheck and (inp.bias is CheckBias.none or lab.bias is inp.bias)

        first = targets[: inp.top] if inp.top and rnd is not None else targets  # `top`: a part of the round only
        todo = [p for p in first if not keep(p)]
        groups: dict[CheckTime, list[Place]] = {}
        for p in todo:
            groups.setdefault(when[p.id], []).append(p)
        verdicts: dict = {}
        for at, group in groups.items():
            verdicts |= await check_places(
                ctx, search.id, card, group, bias=inp.bias, exclude=inp.exclude, round_id=rnd.id if rnd else None,
                year=at.year, year_from=at.year_from, direction=at.direction,
            )  # fmt: skip
        labels = labels_at(await ctx.store.labels_for_search(search.id), when)
        if inp.target == "examples" or any(p.origin is PlaceOrigin.example for p in todo):
            for p in todo:
                if p.origin is PlaceOrigin.example and p.id in verdicts and verdicts[p.id].label is not None:
                    await ctx.store.update_place(p.id, accepted=verdicts[p.id].label in YES)
        out = await self._report(ctx, search, inp, targets, todo, labels, rnd, verdicts)
        log.info(
            "v2 check",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "target": inp.target,
                   "round": rnd.n if rnd else None, "checked": out.checked, "kept": out.kept_labels,
                   "found": out.found, "expected": out.expected, "diagnosis": out.diagnosis, "bias": inp.bias.value,
                   "ms": int((time.monotonic() - t0) * 1000)},
        )  # fmt: skip
        what = f"round {rnd.n}" if rnd else inp.target
        summary = f"{search.handle} {what}: checked {out.checked}, found {out.found}" + (
            f" of {out.expected} expected ({out.diagnosis.value})" if out.diagnosis and out.expected is not None else ""
        )
        return ToolResult(output=out, summary=summary[:200], search_id=search.id)

    async def _report(
        self, ctx: ToolContext, search: Search, inp: CheckIn, targets: list[Place], todo: list[Place],
        labels: dict[UUID, Label], rnd: Round | None, verdicts: dict,
    ) -> CheckOut:  # fmt: skip
        tl = [labels.get(p.id) for p in targets]
        tiers = dict(Counter(Tier(lab.label.value) if lab else Tier.unchecked for lab in tl))
        found = sum(1 for lab in tl if lab and lab.label in YES)
        checked = sum(1 for p in todo if verdicts.get(p.id) and verdicts[p.id].label is not None)
        capped = sum(1 for p in todo if verdicts.get(p.id) and verdicts[p.id].cap_reason)
        negatives = sum(1 for lab in labels.values() if lab.score <= -0.5)
        thin = negatives < THIN_NEGATIVES
        warnings = []
        if missing := sum(1 for p in todo if not (verdicts.get(p.id) and verdicts[p.id].label is not None)):
            warnings.append(f"{missing} places got no answer (no image or an error): they stay unchecked")
        if thin:
            warnings.append(f"only {negatives} checked negatives: a refine leans on background cells")
        if note := coarse_note([verdicts[p.id] for p in todo if p.id in verdicts]):
            warnings.append(note)
        expected = min(search.expected_results, search.potential_results) if search.expected_results else None
        diagnosis, instead, band = None, [], []
        if rnd is not None:
            results = await ctx.store.results_for_round(rnd.id)
            ranked = [(r.rank, labels.get(r.place_id)) for r in results]
            diagnosis, instead = diagnose(ranked, expected)
            band = bands(ranked)
            await ctx.store.update_round(rnd.id, diagnosis=diagnosis, check_bias=inp.bias)
            places = {p.id: p for p in targets}
            items = [
                result_item(r, places[r.place_id], labels.get(r.place_id)) for r in results if r.place_id in places
            ]
            scope = await ctx.store.get_scope(rnd.scope_id)
            await ctx.events.emit(
                EventType.round,
                RoundData(
                    search_id=search.id, round_id=rnd.id, n=rnd.n, type=rnd.type,
                    resolution_m=scope.resolution_m if scope else rnd.resolution_m, results=items, **round_time(rnd),
                    tier_counts=dict(Counter(it.tier for it in items)),
                ),
            )  # fmt: skip
            nxt = NEXT[diagnosis] + ("" if "refine" in NEXT[diagnosis] else " Refine: search(type='refine').")
            unchecked = sum(lab is None for lab in tl)
            if inp.top and unchecked:  # a part of the round: the diagnosis is on too few places to act on
                nxt = (
                    f"Round {rnd.n}: {found} yes among the first {len(tl) - unchecked} checked, {unchecked} places "
                    "not checked yet. Compare with the other round, then check the round you keep in full."
                )
            elif rnd.change is not None and diagnosis in CHANGE_RETRY:
                nxt += CHANGE_HINT
        elif inp.target == "examples" or any(p.origin is PlaceOrigin.example for p in targets):
            acc = sum(
                1 for p in await ctx.store.get_places(search.id) if p.origin is PlaceOrigin.example and p.accepted
            )
            nxt = f"{acc} accepted examples: search(type='initial') when happy, else find_examples for more."
        else:
            nxt = "Checked; refine with search(type='refine') or show the round."
        return CheckOut(
            status=ToolStatus.ok, next=nxt[:300], budget=await ctx.budget(), warnings=warnings,
            search_id=search.handle, round=rnd.n if rnd else None, checked=checked,
            kept_labels=len(targets) - len(todo),
            tier_counts=tiers, found=found, expected=expected, diagnosis=diagnosis, bands=band, instead=instead,
            capped=capped, thin_negatives=thin,
        )  # fmt: skip
