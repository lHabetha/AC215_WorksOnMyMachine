"""The `find_feedback` tool (P38): a follow-up's way back into an earlier search.

Without a diagnosis it returns the search's full record, built from the store with no model call: the messages
about it, the scope, the examples, every tool call, labels by tier, every result of every round, what was shown,
and an `untried` list. A long record is paged at line boundaries, never cut.

With a diagnosis (what the user wants, the complaint, the step that caused it, evidence, what to change) it checks
the form and unlocks changes to the search (G5). Acceptance is the agent_steps row of this call
(output.diagnosis_accepted); `diagnosis_accepted()` reads it for the G5 gate. The try-again rule (a round identical
to an earlier one is refused) is G4 in `search`; the untried list says what is left to change.
"""

from collections import Counter
from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import (
    MAX_POTENTIAL,
    CheckBias,
    Complaint,
    ExampleSource,
    Gate,
    Label,
    LoopStep,
    Place,
    PlaceOrigin,
    Resolution,
    Round,
    Search,
    SearchType,
    Step,
    ToolStatus,
    search_line,
    tier_of,
)
from earthgrep.chats import ChatStore, latest_labels
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import FeedbackDiagnosis, FindFeedbackIn, FindFeedbackOut
from earthgrep_agents.v2.tools.common import (
    ToolFail,
    changed_line,
    example_refs,
    fail_result,
    load_search,
    result_ref,
)

log = get_logger("agents")

RECORD_PAGE_CHARS = 16_000  # about 4k tokens per page
NO_CHANGE = {Complaint.question_only, Complaint.unclear}
REDO_NEXT: dict[LoopStep, str] = {
    LoopStep.scope: "Change the scope (set_scope or set_polygon), then search, check and show.",
    LoopStep.examples: "Add different examples (find_examples: other tags, Wikidata or the web), then search.",
    LoopStep.search: "Run a new round (search: refine, or initial on changed examples), then check and show.",
    LoopStep.check: "Check again with the new bias (check with recheck=true), then search(type=refine) and show.",
    LoopStep.show: "Call show with the filter the user asked for; no new search is needed.",
}


async def record_lines(store: ChatStore, search: Search) -> tuple[list[str], list[str]]:
    """The search's record as markdown lines, and the untried list."""
    L = [f"# {search_line(search)}"]
    msgs = await store.list_messages(search.chat_id)
    users = [m for m in msgs if m.role == "user"]
    if users:
        L += ["", "## New message", users[-1].text]
    about = []
    for i, m in enumerate(msgs):
        if m.search_id == search.id and m.role == "agent":
            prev = next((u for u in reversed(msgs[:i]) if u.role == "user"), None)
            about += [f"- user: {prev.text}"] if prev and prev is not users[-1] else []
            about.append(f"- agent ({m.kind.value if m.kind else m.status.value}): {m.text}")
    L += ["", "## Earlier messages about this search", *(about or ["- none"])]

    scope = await store.get_scope(search.scope_id) if search.scope_id else None
    L += ["", "## Scope"]
    if scope:
        L.append(
            f"{scope.label} ({scope.kind}: {', '.join(scope.regions) or '-'}) · {int(scope.resolution_m)} m · "
            f"{scope.year} · {scope.cells:,} cells · coverage {scope.coverage:.0%} · expected "
            f"{scope.expected_results} · potential {search.potential_results} · possible {scope.search_possible}"
        )
    else:
        L.append("none yet")
    if c := search.concept_card:
        L.append(f"Concept: {c.label}; features: {', '.join(c.features)}; look-alikes: {', '.join(c.look_alikes)}")

    places = await store.get_places(search.id)
    labels = await store.labels_for_search(search.id)
    latest = latest_labels(labels)
    refs = example_refs(places)
    examples = [p for p in places if p.origin is PlaceOrigin.example]
    L += ["", f"## Examples ({len(examples)}, {sum(bool(p.accepted) for p in examples)} accepted)"]
    for p in sorted(examples, key=lambda p: refs[p.id]):
        lab = latest.get(p.id)
        L.append(
            f"- {refs[p.id]} {p.source} {p.ref or ''} {p.name or ''} ({p.region or '-'}) · "
            f"{tier_of(lab.label if lab else None).value} · {'accepted' if p.accepted else 'rejected'}"
            + (f" — {lab.reason}" if lab and lab.reason else "")
        )

    steps = await store.steps_for_search(search.id)
    calls = [f"- {s.name} [{s.status or '-'}]: {s.summary}" for s in steps]
    L += ["", "## Tool calls", *(calls or ["- none"])]

    tiers = Counter(tier_of(lab.label).value for lab in latest.values())
    marks = sum(lab.source == "user" for lab in latest.values())
    looks = sum(lab.source == "agent" for lab in latest.values())
    L += ["", "## Labels by tier", ", ".join(f"{t} {n}" for t, n in sorted(tiers.items())) or "none"]
    L += [f"({marks} from the user's own marks)"] if marks else []
    L += [f"({looks} set by the agent after looking at the image itself, over Haiku's)"] if looks else []

    rounds = await store.list_rounds(search.id)
    for i, r in enumerate(rounds):
        L += ["", f"## Round {r.n} · {r.type.value} · {int(r.resolution_m)} m · {len(r.example_ids)} examples"]
        L.append(
            f"scanned {r.cells_scanned or 0:,} of {r.cells_in_scope or 0:,} cells · check bias {r.check_bias.value}"
            f" · diagnosis {r.diagnosis.value if r.diagnosis else '-'}"
            + (f" · LR on {r.label_count} labels (+{r.lr.background} background)" if r.lr else "")
        )
        if ch := changed_line(rounds[i - 1] if i else None, r):
            L.append(ch)
        for res in await store.results_for_round(r.id):
            lab = latest.get(res.place_id)
            L.append(
                f"- {result_ref(r.n, res.rank)} {res.score:.4f} {tier_of(lab.label if lab else None).value}"
                + (" (agent's look)" if lab and lab.source == "agent" else "")
                + (f" — {lab.reason}" if lab and lab.reason else "")
                + (f" (instead: {lab.instead})" if lab and lab.instead else "")
            )
    shows = [s for s in steps if s.name == "show"]
    L += ["", "## Shown", f"{search.shown} places of the latest shown round"]
    L += [f"- round {(s.output or {}).get('round')}, filter {s.input.get('filter', 'default')}" for s in shows]
    return L, untried(search, examples, labels, rounds)


def untried(search: Search, examples: list[Place], labels: list[Label], rounds: list[Round]) -> list[str]:
    used_src = {p.source for p in examples}
    out = [f"examples from {s.value}" for s in ExampleSource if s not in used_src]
    used_bias = {lab.bias for lab in labels}
    out += [f"check with bias {b.value}" for b in CheckBias if b is not CheckBias.none and b not in used_bias]
    refines = [r for r in rounds if r.type is SearchType.refine]
    if not refines:
        out.append("refine (LR)")
    elif new := sum(lab.created_at > refines[-1].created_at for lab in labels):
        out.append(f"refine on the {new} labels added since round {refines[-1].n}")
    if search.resolution_m:
        other = Resolution.m320 if search.resolution_m is Resolution.m40 else Resolution.m40
        out.append(f"{int(other)} m resolution")
    if search.potential_results < MAX_POTENTIAL:
        out.append(f"more potential results (only if the user asks; up to {MAX_POTENTIAL})")
    out.append("a different scope (set_scope or set_polygon)")
    return out


def paginate(lines: list[str], size: int = RECORD_PAGE_CHARS) -> list[str]:
    """Pages of whole lines (a single longer line is its own page: never cut)."""
    pages, cur, n = [], [], 0
    for line in lines:
        if cur and n + len(line) + 1 > size:
            pages.append("\n".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += len(line) + 1
    return [*pages, "\n".join(cur)] if cur else pages or [""]


def _read_record(step: Step, search_id: UUID, current: UUID | None) -> bool:
    """An earlier find_feedback call of this message that returned the record (a refused diagnosis returns it too)."""
    if step.name != "find_feedback" or step.search_id != search_id or step.id == current:
        return False
    return not step.input.get("diagnosis") or bool((step.output or {}).get("record"))


async def diagnosis_accepted(store: ChatStore, message_id: UUID, search_id: UUID) -> bool:
    """G5: did this message's find_feedback accept a diagnosis for this search?"""
    return any(
        s.name == "find_feedback" and s.search_id == search_id and (s.output or {}).get("diagnosis_accepted")
        for s in await store.steps_for_message(message_id)
    )


def check_form(d: FeedbackDiagnosis) -> str | None:
    """Why the form is not valid (None = valid)."""
    if d.complaint is Complaint.unclear and not d.question:
        return "complaint 'unclear' needs a question for the user"
    if d.question:
        return None
    if d.complaint not in NO_CHANGE and d.complaint is not Complaint.show_differently and d.caused_by is None:
        return "name the step that caused it (caused_by)"
    if d.complaint not in NO_CHANGE and not d.change.strip():
        return "say what to change"
    return None


class FindFeedbackTool:
    name = "find_feedback"
    input_model = FindFeedbackIn
    output_model = FindFeedbackOut

    async def run(self, ctx: ToolContext, inp: FindFeedbackIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, FindFeedbackOut, f, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: FindFeedbackIn) -> ToolResult:
        search = (await load_search(ctx, inp.search_id, need_scope=False)).search
        lines, todo = await record_lines(ctx.store, search)
        pages = paginate(lines)
        d = inp.diagnosis
        base: dict[str, Any] = {
            "search_id": search.handle,
            "pages": len(pages),
            "untried": todo,
            "budget": await ctx.budget(),
        }
        if d is None:
            page = min(inp.page, len(pages))
            more = f"Read page {page + 1} of {len(pages)}, then" if page < len(pages) else "Now"
            out = FindFeedbackOut(
                status=ToolStatus.ok, next=f"{more} call find_feedback again with your diagnosis.", page=page,
                record=pages[page - 1], **base,
            )  # fmt: skip
            return ToolResult(out, f"{search.handle} record page {page}/{len(pages)}", search_id=search.id)

        steps = await ctx.store.steps_for_message(ctx.message_id)
        problem = None
        if not any(_read_record(s, search.id, ctx.step_id) for s in steps):
            problem = "read the record first"
        problem = problem or check_form(d)
        if problem:
            out = FindFeedbackOut(
                status=ToolStatus.refused, gate=Gate.G5, next="Fix the diagnosis and send it again.", page=1,
                record=pages[0], warnings=[problem], **base,
            )  # fmt: skip
            return ToolResult(out, f"{search.handle} diagnosis refused: {problem}", search_id=search.id)

        redo = LoopStep.show if d.complaint is Complaint.show_differently else d.caused_by
        if d.question or d.complaint is Complaint.question_only:
            redo = None
        if d.question:
            nxt = f"Ask the user: {d.question}"
        elif redo is None:
            nxt = "Answer the user's question from the record; nothing changes."
        else:
            nxt = REDO_NEXT[redo]
            if d.complaint is Complaint.try_again:
                nxt += " A round identical to an earlier one is refused: change something from untried."
        out = FindFeedbackOut(
            status=ToolStatus.ok, next=nxt[:300], page=1, diagnosis_accepted=True, redo_from=redo, **base
        )
        log.info(
            "v2 find_feedback diagnosis",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id),
                   "complaint": d.complaint.value, "redo_from": redo.value if redo else None},
        )  # fmt: skip
        full = out.model_dump(mode="json") | {"diagnosis": d.model_dump(mode="json")}
        summary = f"{search.handle} diagnosis: {d.complaint.value}, redo from {redo.value if redo else '-'}"
        return ToolResult(out, summary, full=full, reply_now=bool(d.question), search_id=search.id)
