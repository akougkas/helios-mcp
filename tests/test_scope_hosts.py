"""End-to-end stdio tests: each host's MCP config yields its agent scope overlay.

For each supported host (Claude Code, Codex, Copilot CLI, PanCode), this module
generates the host's native MCP config file with ``HELIOS_AGENT``,
``HELIOS_DIR``, and ``HELIOS_PROJECT``, parses the ``env`` mapping back out of
that config file, launches the real ``helios-mcp`` server over stdio with that
environment, and verifies that ``get_scope`` and ``get_behavioral_context``
return that host's declared per-project and per-agent overlay.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .test_host_integration import (
    REPO_ROOT,
    SERVER_ID,
    write_claude_config,
    write_codex_config,
    write_copilot_config,
    write_pancode_config,
)

HOSTS = ("claude-code", "codex", "copilot", "pancode")

HOST_SPEC: dict[str, dict[str, Any]] = {
    "claude-code": {
        "persona": "developer",
        "user_intent": "Claude user preference: cite paths and lines.",
        "project_intent": "Claude project rule: keep diffs minimal.",
        "dimension": "narration",
        "state": "silent_action",
    },
    "codex": {
        "persona": "developer",
        "user_intent": "Codex user preference: direct edits.",
        "project_intent": "Codex project rule: run pytest before finishing.",
        "dimension": "interaction_agency",
        "state": "assumes_and_acts",
    },
    "copilot": {
        "persona": "researcher",
        "user_intent": "Copilot user preference: stay concise.",
        "project_intent": "Copilot project rule: verify shell commands.",
        "dimension": "communication_register",
        "state": "terse",
    },
    "pancode": {
        "persona": "developer",
        "user_intent": "PanCode user preference: terse peer tone.",
        "project_intent": "PanCode project rule: honor safety rails.",
        "dimension": "risk_caution",
        "state": "checks_before_acting",
    },
}


def _write_scopes(helios_dir: Path, project_dir: Path) -> None:
    """Write user ``config.yaml`` and project ``.helios.yaml`` for all four hosts."""
    helios_dir.mkdir(parents=True, exist_ok=True)
    project_dir.mkdir(parents=True, exist_ok=True)

    user_config = {
        "version": 1,
        "persona": "developer",
        "intent": "User default: be accurate and direct.",
        "agents": {
            host: {"intent": spec["user_intent"]}
            for host, spec in HOST_SPEC.items()
        },
    }
    (helios_dir / "config.yaml").write_text(
        yaml.safe_dump(user_config, sort_keys=False), encoding="utf-8"
    )

    project_config = {
        "version": 1,
        "intent": "Project default: preserve public API.",
        "agents": {
            host: {
                "persona": spec["persona"],
                "intent": spec["project_intent"],
                "weight": 0.0,
                "dimensions": {spec["dimension"]: spec["state"]},
            }
            for host, spec in HOST_SPEC.items()
        },
    }
    (project_dir / ".helios.yaml").write_text(
        yaml.safe_dump(project_config, sort_keys=False), encoding="utf-8"
    )


def _generate_and_parse_host_launch(
    host: str,
    config_root: Path,
    helios_dir: Path,
) -> tuple[str, list[str], dict[str, str]]:
    """Generate the host's native MCP config and read back ``(command, args, env)``."""
    extra_env = {"HELIOS_DIR": str(helios_dir)}
    source = str(REPO_ROOT)
    if host == "claude-code":
        path = write_claude_config(config_root, source=source, env_vars=extra_env)
        entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"][SERVER_ID]
        return str(entry["command"]), list(entry["args"]), dict(entry["env"])
    if host == "codex":
        path = write_codex_config(
            config_root / "codex_home", source=source, env_vars=extra_env
        )
        entry = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"][SERVER_ID]
        return str(entry["command"]), list(entry["args"]), dict(entry["env"])
    if host == "copilot":
        path = write_copilot_config(
            config_root / "copilot_home", source=source, env_vars=extra_env
        )
        entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"][SERVER_ID]
        return str(entry["command"]), list(entry["args"]), dict(entry["env"])
    if host == "pancode":
        path = write_pancode_config(config_root, source=source, env_vars=extra_env)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        entry = next(s for s in data["servers"] if s["id"] == SERVER_ID)
        return str(entry["command"]), list(entry["args"]), dict(entry["env"])
    raise ValueError(f"unknown host: {host}")


def _extract_tool_json(result: Any) -> dict[str, Any]:
    """Extract the structured JSON dict from a FastMCP ``CallToolResult``."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return dict(structured)
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return dict(json.loads(text))
    raise AssertionError(f"No JSON content in tool result: {result!r}")


@pytest.mark.parametrize("host", HOSTS)
async def test_host_config_stdio_scope_and_context(host: str, tmp_path: Path) -> None:
    helios_dir = tmp_path / "helios_home"
    project_dir = tmp_path / "sample-project"
    config_root = tmp_path / f"cfg-{host}"
    config_root.mkdir()
    _write_scopes(helios_dir, project_dir)

    command, args, host_env = _generate_and_parse_host_launch(
        host, config_root, helios_dir
    )
    assert host_env["HELIOS_AGENT"] == host
    assert "HELIOS_PROJECT" not in host_env

    resolved_cmd = shutil.which(command)
    assert resolved_cmd is not None, f"{command} binary must be on PATH"
    server_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("HELIOS_") and k != "CLAUDECODE"
    }
    server_env.update(
        {
            "HOME": str(tmp_path),
            "UV_PYTHON": sys.executable,
            "UV_TOOL_DIR": str(tmp_path / "uv-tools"),
            **host_env,
        }
    )
    params = StdioServerParameters(
        command=resolved_cmd,
        args=args,
        env=server_env,
        cwd=str(project_dir),
    )

    spec = HOST_SPEC[host]
    async with (
        stdio_client(params) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()

        scope_res = await session.call_tool("get_scope", {})
        assert not scope_res.is_error, scope_res
        scope = _extract_tool_json(scope_res)

        assert scope["agent"] == host
        assert scope["project"] == project_dir.name
        assert scope["persona"] == spec["persona"]

        intent_sources = [item["source"] for item in scope["intents"]]
        assert intent_sources == ["user", f"user:{host}", "project", f"project:{host}"]
        intent_texts = [item["intent"] for item in scope["intents"]]
        assert spec["user_intent"] in intent_texts
        assert spec["project_intent"] in intent_texts

        project_agent_layer = next(
            layer for layer in scope["layers"] if layer["source"] == f"project:{host}"
        )
        assert project_agent_layer["persona"] == spec["persona"]
        assert project_agent_layer["dimensions"] == [spec["dimension"]]

        ctx_res = await session.call_tool("get_behavioral_context", {})
        assert not ctx_res.is_error, ctx_res
        ctx = _extract_tool_json(ctx_res)

        assert ctx["persona"] == spec["persona"]
        assert ctx["scope"]["agent"] == host
        assert ctx["scope"]["project"] == project_dir.name
        assert spec["user_intent"] in ctx["behavioral_context"]
        assert spec["project_intent"] in ctx["behavioral_context"]
