"""The agents a chat can talk to (v2/agents.py): only the default agent; old chats of removed agents read as it."""

from datetime import UTC, datetime
from uuid import uuid4

from earthgrep.agent_schemas import AgentName, Chat
from earthgrep_agents.v2.agents import agent_of, registry_for
from earthgrep_agents.v2.registry import default_registry


def test_agent_of_reads_meta_and_falls_back() -> None:
    assert agent_of("default") is AgentName.default
    assert agent_of(None) is AgentName.default
    assert agent_of("massachusetts") is AgentName.default  # the removed agent
    assert agent_of("mars") is AgentName.default


def test_registry_for_the_default_agent() -> None:
    assert registry_for(AgentName.default).names() == default_registry().names()


def test_a_stored_chat_of_a_removed_agent_reads_as_default() -> None:
    now = datetime.now(UTC)
    row = {"id": uuid4(), "user_id": "u", "agent": "massachusetts", "created_at": now, "updated_at": now}
    assert Chat.model_validate(row).agent is AgentName.default
