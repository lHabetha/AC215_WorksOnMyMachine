"""Step recorder of the v2 agent (P15): one agent_steps row per model call, tool call and gate refusal, with the
job, user, chat, message and search ids, its duration and the FULL tool output (what find_feedback, G5 and show
read, and what GET /api/v1/steps/{id} returns).

A tool call's row is written before the tool runs, so `ctx.step_id` names it while the tool works (ledger rows and
the tool's own step lookups point at it); it is completed with output, summary, status, ms and the search id after.
Before every step the recorder asks whether Stop was pressed (`cancel_check`, e.g. earthgrep.jobs.cancel_requested)
and sets `ctx.cancel`; the loop then finishes the step it is in and ends.
"""

import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from earthgrep.agent_schemas import EventType, Step, StepKind, ToolEnd, ToolStart, ToolStatus, new_id
from earthgrep.chats import utcnow
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import GateVerdict, Tool, ToolContext, ToolResult
from earthgrep_agents.v2.schemas import ToolIn

log = get_logger("agents")
CancelCheck = Callable[[], Awaitable[bool]]


class StepRecorder:
    def __init__(self, ctx: ToolContext, cancel_check: CancelCheck | None = None, first_seq: int = 1) -> None:
        self.ctx = ctx
        self.cancel_check = cancel_check
        self.seq = first_seq - 1
        self._t0: dict[UUID, float] = {}

    async def poll_cancel(self) -> bool:
        """True once Stop was pressed (also sets ctx.cancel)."""
        if not self.ctx.cancel.is_set() and self.cancel_check is not None and await self.cancel_check():
            self.ctx.cancel.set()
            log.info("cancel seen", extra={"job_id": self.ctx.job_id, "run_id": self.ctx.run_id})
        return self.ctx.cancel.is_set()

    async def begin(self, kind: StepKind, name: str, input: dict[str, Any], search_id: UUID | None = None) -> Step:
        await self.poll_cancel()
        self.seq += 1
        c = self.ctx
        step = Step(
            id=new_id(), job_id=c.job_id, user_id=c.user_id, chat_id=c.chat_id, message_id=c.message_id,
            search_id=search_id or c.search_id, seq=self.seq, kind=kind, name=name, input=input, started_at=utcnow(),
        )  # fmt: skip
        await c.store.add_step(step)
        self._t0[step.id] = time.monotonic()
        return step

    async def end(
        self,
        step: Step,
        output: dict[str, Any] | None,
        summary: str = "",
        status: ToolStatus | None = None,
        search_id: UUID | None = None,
    ) -> Step:
        ms = round(1000 * (time.monotonic() - self._t0.pop(step.id, time.monotonic())))
        fields: dict[str, Any] = {"output": output, "summary": summary[:500], "status": status, "ms": ms}
        if search_id is not None:
            fields["search_id"] = search_id
        done = await self.ctx.store.update_step(step.id, **fields)
        log.info(
            "step",
            extra={"run_id": self.ctx.run_id, "job_id": step.job_id, "seq": step.seq, "kind": step.kind.value,
                   "step_name": step.name, "status": status.value if status else None, "ms": ms},
        )  # fmt: skip
        return done

    async def model_call(self, name: str, input: dict[str, Any]) -> ModelStep:
        """Open a model call's row (input: what is worth keeping, not the whole prompt); `await .done()` closes it."""
        return ModelStep(self, await self.begin(StepKind.model_call, name, input))

    async def gate(self, verdict: GateVerdict, tool: str, call_id: str) -> None:
        """A gate that refused (or warned about) a tool call."""
        step = await self.begin(StepKind.gate, verdict.gate.value, {"tool": tool, "call_id": call_id})
        status = ToolStatus.refused if verdict.refuse else ToolStatus.ok
        await self.end(step, verdict.model_dump(mode="json"), f"{verdict.gate.value}: {verdict.message}", status)

    async def run_tool(self, tool: Tool, inp: ToolIn, call_id: str) -> ToolResult:
        """Run one tool call: the row first (ctx.step_id), tool_start, the tool, the full output, tool_end.
        A tool that raises is recorded as status error and the exception goes on to the loop."""
        c = self.ctx
        step = await self.begin(StepKind.tool_call, tool.name, _dump(inp))
        c.step_id = step.id
        start = ToolStart(call_id=call_id, step_id=step.id, tool=tool.name, input=step.input, search_id=step.search_id)
        await c.events.emit(EventType.tool_start, start)
        try:
            res = await tool.run(c, inp)
        except Exception as e:
            done = await self.end(step, {"error": repr(e)[:2000]}, f"{tool.name} failed", ToolStatus.error)
            end = ToolEnd(call_id=call_id, step_id=step.id, tool=tool.name, status=ToolStatus.error,
                          summary=done.summary, ms=done.ms)  # fmt: skip
            await c.events.emit(EventType.tool_end, end)
            raise
        finally:
            c.step_id = None
        if res.search_id is not None:
            c.search_id = res.search_id
        full = res.full if res.full is not None else res.output.model_dump(mode="json")
        done = await self.end(step, full, res.summary, res.output.status, res.search_id or c.search_id)
        end = ToolEnd(call_id=call_id, step_id=step.id, tool=tool.name, status=res.output.status,
                      summary=res.summary, next=res.output.next, ms=done.ms)  # fmt: skip
        await c.events.emit(EventType.tool_end, end)
        return res


def _dump(inp: ToolIn | None) -> dict[str, Any]:
    return {} if inp is None else inp.model_dump(mode="json", exclude_none=True)


class ModelStep:
    """The open row of one orchestrator call (loop.ModelStep)."""

    def __init__(self, rec: StepRecorder, step: Step) -> None:
        self.rec, self.step = rec, step

    async def done(self, output: dict[str, Any], summary: str) -> None:
        self.step = await self.rec.end(self.step, output, summary)
