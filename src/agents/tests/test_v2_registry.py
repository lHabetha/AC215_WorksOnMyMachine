import pytest

from earthgrep_agents.settings import AgentSettings
from earthgrep_agents.v2.registry import ToolRegistry, default_registry, tool_doc
from earthgrep_agents.v2.tools.show import ShowTool


def test_default_registry_has_merged_tools_in_contract_order() -> None:
    reg = default_registry()
    names = reg.names()
    for n in ("set_scope", "set_polygon", "search", "look", "show", "find_feedback"):
        assert n in names
    order = [
        "set_scope", "set_polygon", "find_examples", "search", "check", "look", "show", "find_feedback", "make_file"
    ]  # fmt: skip
    assert names == [n for n in order if n in names]
    assert reg.get("search").directions


def test_definitions_docs_schemas_and_server_tools() -> None:
    reg = ToolRegistry([ShowTool()])
    defs = reg.definitions(AgentSettings(_env_file=None))
    assert defs[0]["name"] == "show"
    assert defs[0]["description"] == tool_doc("show")
    assert defs[0]["input_schema"]["properties"]["search_id"]
    assert [d["name"] for d in defs[1:]] == ["web_search", "web_fetch"]
    assert defs[1]["max_uses"] == 50


def test_unknown_tool_refused() -> None:
    class Bogus:
        name = "bogus"

    with pytest.raises(ValueError, match="bogus"):
        ToolRegistry([Bogus()])
