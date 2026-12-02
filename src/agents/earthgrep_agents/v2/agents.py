"""The agents a chat can talk to (earthgrep.agent_schemas.AgentName), each a system prompt and a tool set.

- `default`: Earthgrep over the whole index (system.md, default_registry()).

A chat's agent is fixed by its first message (earthgrep_api.chats.start_turn) and reaches the worker as the job's
meta["agent"] (ToolContext.agent). Example questions belong in the prompts and tool docs, never in code.
"""

from earthgrep.agent_schemas import AgentName
from earthgrep_agents.v2.registry import ToolRegistry, default_registry


def agent_of(value: object) -> AgentName:
    """A job's meta["agent"] (or a chat's) as an AgentName; anything unknown or missing is the default agent."""
    try:
        return AgentName(str(value)) if value else AgentName.default
    except ValueError:
        return AgentName.default


def registry_for(agent: AgentName) -> ToolRegistry:
    """The tools of an agent (only the default agent exists)."""
    return default_registry()
