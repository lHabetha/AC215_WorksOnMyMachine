"""The v2 agent's fixed tool set (P27): every Earthgrep tool plugs in here by name, plus Anthropic's web_search and
web_fetch server tools. The list never changes within a chat (a changed tool list breaks the prompt cache).

Tool modules live in v2/tools/<tool>.py (agents 5, 6, 7) and implement `earthgrep_agents.v2.api.Tool`. A tool whose
module has not landed yet is simply missing from `default_registry()`; the loop answers an unknown tool name with an
error result, never a crash.
"""

import importlib
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from earthgrep.agent_schemas import SearchType
from earthgrep.runlog import get_logger
from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.api import Tool
from earthgrep_agents.v2.schemas import TOOLS

log = get_logger("agents")
DOCS_DIR = Path(__file__).parent / "docs"
WEB_SEARCH_TYPE = "web_search_20260318"  # as the MS2 harness (prompts.tools)
WEB_FETCH_TYPE = "web_fetch_20260318"
TOOL_ORDER = tuple(TOOLS)  # set_scope, set_polygon, find_examples, search, check, look, show, find_feedback, make_file


def tool_doc(name: str) -> str:
    """The tool's description: its markdown doc (v2/docs/<tool>.md, DRAFT banner included)."""
    p = DOCS_DIR / f"{name}.md"
    return p.read_text() if p.exists() else f"The {name} tool."


class ToolRegistry:
    """Tools by name, in TOOL_ORDER. `definitions()` is the `tools` parameter of every orchestrator call."""

    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self.tools: dict[str, Tool] = {}
        for t in tools:
            self.register(t)

    def register(self, tool: Tool) -> None:
        if tool.name not in TOOLS:
            raise ValueError(f"unknown v2 tool {tool.name!r}; tools are fixed by the contract (v2/schemas.TOOLS)")
        self.tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    def names(self) -> list[str]:
        return [n for n in TOOL_ORDER if n in self.tools]

    def definitions(self, settings: AgentSettings) -> list[dict[str, Any]]:
        """Anthropic tool definitions: each tool's doc as description and its *In JSON schema as input_schema,
        then the two server tools. The last definition carries the cache breakpoint for tools + system."""
        defs: list[dict[str, Any]] = [
            {"name": n, "description": tool_doc(n), "input_schema": self.tools[n].input_model.model_json_schema()}
            for n in self.names()
        ]
        n = settings.web_search_max_uses
        defs.append({"type": WEB_SEARCH_TYPE, "name": "web_search", "max_uses": n, "response_inclusion": "excluded"})
        defs.append(
            {"type": WEB_FETCH_TYPE, "name": "web_fetch", "max_uses": n, "max_content_tokens": 20000,
             "response_inclusion": "excluded"}
        )  # fmt: skip
        return defs


def _try(module: str, build: Callable[[Any], Tool]) -> Tool | None:
    try:
        return build(importlib.import_module(f"earthgrep_agents.v2.tools.{module}"))
    except ImportError as e:
        log.warning("v2 tool not available", extra={"tool": module, "error": repr(e)})
        return None


def default_registry() -> ToolRegistry:
    """Every tool whose module is on main. set_polygon picks the fake OSM database itself with EARTHGREP_FAKES."""

    def search(m: Any) -> Tool:
        try:
            from earthgrep_agents.v2.tools.refine import refine_scan
        except ImportError:
            return m.SearchTool()
        return m.SearchTool({SearchType.refine: refine_scan})

    builders: list[tuple[str, Callable[[Any], Tool]]] = [
        ("set_scope", lambda m: m.SetScopeTool()),
        ("set_polygon", lambda m: m.SetPolygonTool()),
        ("find_examples", lambda m: m.FindExamplesTool()),
        ("search", search),
        ("check", lambda m: m.CheckTool()),
        ("look", lambda m: m.LookTool()),
        ("show", lambda m: m.ShowTool()),
        ("find_feedback", lambda m: m.FindFeedbackTool()),
        ("make_file", lambda m: m.MakeFileTool()),
    ]
    reg = ToolRegistry()
    for module, build in builders:
        try:
            tool = _try(module, build)
        except AttributeError as e:
            log.warning("v2 tool class missing", extra={"tool": module, "error": repr(e)})
            tool = None
        if tool is not None:
            reg.register(tool)
    return reg
