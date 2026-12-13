"""The `make_file` tool: a PDF report, CSV or GeoJSON of one round's results, kept with the chat.

Rows come from earthgrep.results_export (the round's results with their latest labels), filtered like `show`; the
counts by tier cover the whole round. Each file is stored with the chat (ChatStore.add_file, chat_files) and
announced by a `file` event; the app shows it as a download card (GET /api/v1/chats/{chat_id}/files/{file_id}).
Reads only: it changes no search, so a follow-up needs no find_feedback first (G5 lets it through).
"""

from collections import Counter

from earthgrep.agent_schemas import (
    FILE_MEDIA_TYPES,
    MAX_FILE_BYTES,
    SHOW_TIERS,
    ChatFile,
    EventType,
    FileData,
    Tier,
    ToolStatus,
    new_id,
)
from earthgrep.chats import utcnow
from earthgrep.results_export import export_rows
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.files import Report, build, file_name
from earthgrep_agents.v2.schemas import MadeFile, MakeFileIn, MakeFileOut
from earthgrep_agents.v2.tools.common import ToolFail, fail_result, load_search, scope_line

log = get_logger("agents")


class MakeFileTool:
    name = "make_file"
    input_model = MakeFileIn
    output_model = MakeFileOut

    async def run(self, ctx: ToolContext, inp: MakeFileIn) -> ToolResult:
        try:
            return await self._run(ctx, inp)
        except ToolFail as f:
            return await fail_result(ctx, MakeFileOut, f, search_id=inp.search_id)

    async def _run(self, ctx: ToolContext, inp: MakeFileIn) -> ToolResult:
        loaded = await load_search(ctx, inp.search_id)
        search, scope = loaded.search, loaded.scope
        assert scope is not None
        rounds = await ctx.store.list_rounds(search.id)
        rnd = next((r for r in rounds if r.n == inp.round), None) if inp.round else (rounds[-1] if rounds else None)
        if rnd is None:
            what = f"no round {inp.round}" if inp.round else "no round yet"
            raise ToolFail(ToolStatus.refused, what, f"Run search on {search.handle} first; a file needs results.")
        rscope = await ctx.store.get_scope(rnd.scope_id) or scope
        rows = await export_rows(ctx.store, search.id, rnd.n)
        tiers = SHOW_TIERS[inp.filter]
        keep = [r for r in rows if Tier(r["tier"]) in tiers]
        if any("energy_shown" in r for r in keep):  # the round's last show had an energy filter: the same places
            keep = [r for r in keep if r["energy_shown"]]
        made_at = utcnow()
        title = inp.title or search.title
        report = Report(
            title=title, scope_line=scope_line(rscope), round=rnd.n, type=rnd.type.value, made_at=made_at, rows=keep,
            total=len(rows), counts=Counter(Tier(r["tier"]) for r in rows), filter=inp.filter, summary=inp.summary,
        )  # fmt: skip
        made: list[MadeFile] = []
        for fmt in dict.fromkeys(inp.formats):
            content = build(fmt, report)
            if len(content) > MAX_FILE_BYTES:
                raise ToolFail(ToolStatus.error, f"the {fmt.value} file is too large", "Use the sure filter.")
            f = ChatFile(
                id=new_id(), chat_id=ctx.chat_id, message_id=ctx.message_id, search_id=search.id, job_id=ctx.job_id,
                user_id=ctx.user_id, format=fmt, name=file_name(title, rnd.n, fmt), media_type=FILE_MEDIA_TYPES[fmt],
                size=len(content), round=rnd.n, places=len(keep), created_at=made_at,
            )  # fmt: skip
            await ctx.store.add_file(f, content)
            await ctx.events.emit(EventType.file, FileData.of(f))
            made.append(MadeFile(name=f.name, format=fmt, size=f.size, places=f.places))
        nxt = (
            "The files are download cards under your answer: say in one line what they hold; no links, no other names."
        )
        out = MakeFileOut(
            status=ToolStatus.ok, next=nxt, budget=await ctx.budget(), search_id=search.handle, round=rnd.n,
            files=made,
        )  # fmt: skip
        if not keep:
            out.warnings.append(f"no places pass the filter '{inp.filter.value}': the files hold only the counts")
        log.info(
            "v2 make_file",
            extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "search": str(search.id), "round": rnd.n,
                   "formats": [m.format.value for m in made], "places": len(keep), "bytes": sum(m.size for m in made)},
        )  # fmt: skip
        summary = f"{search.handle} round {rnd.n}: " + ", ".join(f"{m.name} ({m.places} places)" for m in made)
        return ToolResult(output=out, summary=summary, search_id=search.id)
