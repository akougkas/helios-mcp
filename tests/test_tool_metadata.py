"""Structured-output and annotation metadata tests for the 8 MCP tools.

These tests introspect the server object returned by ``create_server()``
directly (via ``list_tools()``) rather than invoking the tools, so they
assert on the published MCP tool contract: registration, behavior hints
(readOnlyHint/destructiveHint/idempotentHint/openWorldHint), and the
presence of a non-empty structured output schema.
"""

from pathlib import Path

import pytest

from helios_mcp.server import create_server

EXPECTED_HINTS = {
    "list_personas": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
    },
    "get_scope": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
    },
    "get_behavioral_context": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
    },
    # It may auto-accept a confident drift: rewrite the profile, commit it
    # and re-render rendered/<persona>.md.
    "observe_interaction": {
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
    },
    "get_drift_report": {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
    },
    "negotiate_update": {
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
    },
    "import_profile": {
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
    },
    "export_profile": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
    },
}


@pytest.fixture
async def registered_tools(temp_helios_dir: Path) -> dict:
    """Return the {name: Tool} mapping registered on a fresh Helios server."""
    mcp = await create_server(temp_helios_dir)
    return {tool.name: tool for tool in await mcp.list_tools()}


async def test_all_seven_tools_are_registered(registered_tools: dict) -> None:
    assert set(EXPECTED_HINTS) == set(registered_tools)


@pytest.mark.parametrize("tool_name", sorted(EXPECTED_HINTS))
async def test_tool_has_expected_behavior_hints(
    registered_tools: dict, tool_name: str
) -> None:
    tool = registered_tools[tool_name]
    expected = EXPECTED_HINTS[tool_name]

    assert tool.annotations is not None, f"{tool_name} has no annotations"
    assert tool.annotations.read_only_hint is expected["readOnlyHint"]
    assert tool.annotations.destructive_hint is expected["destructiveHint"]
    assert tool.annotations.idempotent_hint is expected["idempotentHint"]
    assert tool.annotations.title, f"{tool_name} has no human-readable title"


@pytest.mark.parametrize("tool_name", sorted(EXPECTED_HINTS))
async def test_tool_publishes_non_empty_output_schema(
    registered_tools: dict, tool_name: str
) -> None:
    tool = registered_tools[tool_name]

    assert tool.output_schema, f"{tool_name} has no output schema"
    assert tool.output_schema.get("type") == "object"
    assert tool.output_schema.get("properties"), (
        f"{tool_name} output schema has no properties"
    )


@pytest.mark.parametrize("tool_name", sorted(EXPECTED_HINTS))
async def test_only_import_reaches_outside_helios_dir(
    registered_tools: dict, tool_name: str
) -> None:
    """import_profile reads a file the caller names; every other tool stays
    inside the local Helios directory."""
    expected = tool_name == "import_profile"
    assert registered_tools[tool_name].annotations.open_world_hint is expected
