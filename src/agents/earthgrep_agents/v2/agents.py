"""The agents a chat can talk to (earthgrep.agent_schemas.AgentName), each a system prompt, a tool set and an area.

- `default`: Earthgrep over the whole index (system.md, default_registry()).
- `massachusetts`: the same search tools, only inside Massachusetts, plus MassGIS's aerial photos (massgis_look) and
  property tax parcels (parcel_info); system.md + massachusetts.md. G8 (v2/gates.py) and `MassachusettsPolygon` keep
  every scope in Massachusetts.

A chat's agent is fixed by its first message (earthgrep_api.chats.start_turn) and reaches the worker as the job's
meta["agent"] (ToolContext.agent). Example questions belong in the prompts and tool docs, never in code.
"""

from earthgrep.agent_schemas import AgentName, Gate, ToolStatus
from earthgrep_agents.v2.api import Tool, ToolContext, ToolResult
from earthgrep_agents.v2.registry import ToolRegistry, _try, default_registry
from earthgrep_agents.v2.schemas import ToolIn
from earthgrep_agents.v2.tools.common import ToolFail, fail_result

MA_REGION = "US-MA"  # the index region id of Massachusetts (earthgrep_tools.aliases)
OUTSIDE_MA = (
    "this agent searches only inside Massachusetts",
    "Tell the user in one line that the Massachusetts agent covers only Massachusetts and that the normal Earthgrep "
    "agent (a new chat, agent picker) covers the rest; or search an area inside Massachusetts.",
)


def agent_of(value: object) -> AgentName:
    """A job's meta["agent"] (or a chat's) as an AgentName; anything unknown or missing is the default agent."""
    try:
        return AgentName(str(value)) if value else AgentName.default
    except ValueError:
        return AgentName.default


def area_regions(agent: AgentName) -> frozenset[str] | None:
    """The index regions an agent may search (None: every region)."""
    return frozenset({MA_REGION}) if agent is AgentName.massachusetts else None


class MassachusettsPolygon:
    """set_polygon for the Massachusetts agent: a polygon that does not touch Massachusetts is refused (G8)."""

    def __init__(self, inner: Tool) -> None:
        self.inner = inner
        self.name, self.input_model, self.output_model = inner.name, inner.input_model, inner.output_model

    async def run(self, ctx: ToolContext, inp: ToolIn) -> ToolResult:
        res = await self.inner.run(ctx, inp)
        if res.output.status is not ToolStatus.ok or res.search_id is None:
            return res
        search = await ctx.store.get_search(res.search_id)
        scope = await ctx.store.get_scope(search.scope_id) if search and search.scope_id else None
        if scope is None or MA_REGION in scope.regions:
            return res
        out = await fail_result(
            ctx, self.output_model, ToolFail(ToolStatus.refused, *OUTSIDE_MA, Gate.G8),
            search_id=getattr(res.output, "search_id", "new"),
        )  # fmt: skip
        out.search_id = res.search_id
        return out


def massachusetts_registry() -> ToolRegistry:
    reg = default_registry()
    if (poly := reg.get("set_polygon")) is not None:
        reg.register(MassachusettsPolygon(poly))
    for module, cls in (("massgis_look", "MassgisLookTool"), ("parcel_info", "ParcelInfoTool")):
        tool = _try(module, lambda m, c=cls: getattr(m, c)())
        if tool is not None:
            reg.register(tool)
    return reg


def registry_for(agent: AgentName) -> ToolRegistry:
    return massachusetts_registry() if agent is AgentName.massachusetts else default_registry()
