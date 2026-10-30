"""The v2 agent loop (P27): one user message = one fresh model conversation.

Entry point `run_message(ctx, steps, text, history)`, called by the worker's job lifecycle (agent 1, v2/steps.py):
- `ctx` is a ToolContext for this message (store, search, checker, meter, events, settings, cancel flag, and
  `search_id` when the user clicked a search or a result);
- `steps` records every model call, tool call and gate verdict in agent_steps (StepRecorder below), emits
  tool_start / tool_end and polls Stop into `ctx.cancel` before each step;
- `history` is the chat's earlier messages (oldest first, without this one).

The loop builds the system prompt and the chat-state message (earlier turns as text + one line per search), calls the
orchestrator through `ctx.meter` (streamed, thinking summarized -> `thinking` events), runs the gates (v2/gates.py,
agent 7) before each tool, runs tools through `steps.run_tool`, and ends with the `final` event. It returns the
FinalData; the caller finishes the message row and the job (cost from `ctx.meter.message_usd`).
"""

from typing import Any, Protocol

from earthgrep.agent_schemas import FinalData, Message
from earthgrep_agents.v2.api import GateVerdict, Tool, ToolContext, ToolResult
from earthgrep_agents.v2.schemas import ToolIn


class ModelStep(Protocol):
    """The agent_steps row of one orchestrator call, opened by StepRecorder.model_call."""

    async def done(self, output: dict[str, Any], summary: str) -> None: ...


class StepRecorder(Protocol):
    """Implemented by agent 1 (v2/steps.py). Every method first polls Stop and sets ctx.cancel when pressed."""

    async def model_call(self, name: str, input: dict[str, Any]) -> ModelStep: ...

    async def run_tool(self, tool: Tool, inp: ToolIn, call_id: str) -> ToolResult:
        """Writes the agent_steps row before the tool runs (ctx.step_id set), runs it, stores the FULL output and the
        search id, emits tool_start / tool_end."""
        ...

    async def gate(self, verdict: GateVerdict, tool: str, call_id: str) -> None: ...


async def run_message(ctx: ToolContext, steps: StepRecorder, text: str, history: list[Message]) -> FinalData:
    """Runs one agent turn and emits its `final` event. Raises LLMUnavailable when Anthropic cannot be reached."""
    raise NotImplementedError("the v2 loop lands with P27")
