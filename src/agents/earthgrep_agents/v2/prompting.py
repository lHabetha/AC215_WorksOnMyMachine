"""Prompts of the v2 orchestrator (P39) and the chat state of a message (P28).

Every prompt is a file: the system prompt `v2/prompts/system.md`, each tool's description `v2/docs/<tool>.md`, the
checker's prompts `v2/prompts/check_*.md`. All carry a DRAFT banner (an HTML comment or a quoted line) until Linus has
approved them; HTML comments are never sent. `prompt_version()` hashes every file the orchestrator reads, so a prompt
change shows in agent_steps and the logs. The review checklist is docs/agent/prompt-review.md.

The chat state starts each user turn (a fresh model conversation per user message): earlier turns as plain text, one
line per search (`search_line`), the active search, and what the routing rules (system.md) need from code: whether
the chat has a search yet and which search the user clicked.
"""

import hashlib
import re
from functools import cache
from pathlib import Path
from uuid import UUID

from earthgrep.agent_schemas import AgentName, Message, Search, search_line

V2 = Path(__file__).parent
PROMPTS = V2 / "prompts"
DOCS = V2 / "docs"
_COMMENT = re.compile(r"<!--.*?-->\s*", re.S)
HISTORY_TURNS = 20  # earlier messages shown as text (the newest ones)
HISTORY_CHARS = 1500  # per message; longer final messages are cut with a note


def strip_comments(text: str) -> str:
    return _COMMENT.sub("", text).strip()


AGENT_PROMPTS = {AgentName.massachusetts: "massachusetts.md"}  # added after system.md (v2/agents.py)


@cache
def system_prompt(agent: AgentName = AgentName.default) -> str:
    text = strip_comments((PROMPTS / "system.md").read_text())
    if (extra := AGENT_PROMPTS.get(agent)) is not None:
        text += "\n\n" + strip_comments((PROMPTS / extra).read_text())
    return text


def prompt_files() -> list[Path]:
    """Every prompt the agent sends a model (orchestrator and checker), for the version hash and the review list."""
    return sorted([*PROMPTS.glob("*.md"), *DOCS.glob("*.md")])


@cache
def prompt_version() -> str:
    h = hashlib.sha256()
    for p in prompt_files():
        h.update(p.name.encode() + p.read_bytes())
    return f"v2-{h.hexdigest()[:10]}"


def is_draft(path: Path) -> bool:
    return "DRAFT" in path.read_text()[:400]


def _turn(m: Message, handles: dict[UUID, str]) -> str:
    who = "User" if m.role == "user" else "Agent"
    text = m.text.strip() or (f"({m.kind.value})" if m.kind else "(no text)")
    if len(text) > HISTORY_CHARS:
        text = text[:HISTORY_CHARS] + " [...cut]"
    tags = [handles[m.search_id]] if m.search_id is not None and m.search_id in handles else []
    if m.role == "agent" and m.kind:
        tags.append(m.kind.value)
    return f"{who}" + (f" ({', '.join(tags)})" if tags else "") + f": {text}"


def chat_state(
    history: list[Message],
    searches: list[Search],
    scope_labels: dict[UUID, str],
    active: UUID | None,
    clicked: UUID | None,
) -> str:
    """The text block before the user's message. `clicked`: the search the user picked in the app (rule 2)."""
    handles = {s.id: s.handle for s in searches}
    parts = []
    turns = [m for m in history if m.text.strip() or m.kind]
    if turns:
        older = len(turns) - HISTORY_TURNS
        lines = [_turn(m, handles) for m in turns[-HISTORY_TURNS:]]
        head = f"({older} older messages not shown)\n" if older > 0 else ""
        parts.append("<earlier_messages>\n" + head + "\n".join(lines) + "\n</earlier_messages>")
    if searches:
        lines = [search_line(s, scope_labels.get(s.id)) for s in searches]
        parts.append("<searches>\n" + "\n".join(lines) + "\n</searches>")
        if active is not None and active in handles:
            parts.append(f"Active search: {handles[active]}.")
    else:
        parts.append('This chat has no search yet: open one with set_scope(search_id="new"), or reply without one.')
    if clicked is not None and clicked in handles:
        h = handles[clicked]
        parts.append(f"The user clicked {h} before writing: this message is about {h}.")
    return "\n\n".join(parts)


def user_turn(state: str, text: str) -> str:
    return f"{state}\n\n<user_message>\n{text.strip()}\n</user_message>"
