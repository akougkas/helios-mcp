"""Host MCP configuration and scratch-HOME integration tests.

Verifies that helios-mcp can be configured and discovered by each supported
MCP host (Claude Code, Codex, Copilot CLI, and PanCode) using isolated scratch
directories under pytest's ``tmp_path`` (which resolves under ``TMPDIR``),
never touching the operator's real home or config directories.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

SERVER_ID = "helios-mcp"
DEFAULT_COMMAND = "uvx"
DEFAULT_ARGS = ["helios-mcp"]


def _base_env(scratch_home: Path) -> dict[str, str]:
    """Build a minimal isolated environment rooted at ``scratch_home``."""
    env = os.environ.copy()
    env["HOME"] = str(scratch_home)
    env["XDG_CONFIG_HOME"] = str(scratch_home / ".config")
    env["XDG_DATA_HOME"] = str(scratch_home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(scratch_home / ".local" / "state")
    env["XDG_CACHE_HOME"] = str(scratch_home / ".cache")
    # Clear any inherited host-specific config overrides so tests stay isolated.
    for key in (
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "COPILOT_HOME",
        "PANCODE_HOME",
        "PANCODE_CONFIG_DIR",
        "PANCODE_DATA_DIR",
        "PANCODE_STATE_DIR",
        "PANCODE_CACHE_DIR",
    ):
        env.pop(key, None)
    return env


def write_claude_config(project_dir: Path, *, env_vars: dict[str, str] | None = None) -> Path:
    """Write a Claude Code project ``.mcp.json`` declaring ``helios-mcp``."""
    entry: dict[str, object] = {
        "type": "stdio",
        "command": DEFAULT_COMMAND,
        "args": DEFAULT_ARGS,
    }
    if env_vars:
        entry["env"] = env_vars
    payload = {"mcpServers": {SERVER_ID: entry}}
    path = project_dir / ".mcp.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def write_codex_config(codex_home: Path, *, env_vars: dict[str, str] | None = None) -> Path:
    """Write a Codex ``config.toml`` declaring ``[mcp_servers.helios-mcp]``."""
    codex_home.mkdir(parents=True, exist_ok=True)
    args_literal = ", ".join(json.dumps(a) for a in DEFAULT_ARGS)
    lines = [
        f"[mcp_servers.{SERVER_ID}]",
        f'command = "{DEFAULT_COMMAND}"',
        f"args = [{args_literal}]",
    ]
    if env_vars:
        lines.append("")
        lines.append(f"[mcp_servers.{SERVER_ID}.env]")
        for k, v in env_vars.items():
            lines.append(f"{k} = {json.dumps(v)}")
    path = codex_home / "config.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_copilot_config(copilot_home: Path, *, env_vars: dict[str, str] | None = None) -> Path:
    """Write a Copilot CLI ``mcp-config.json`` declaring ``helios-mcp``."""
    copilot_home.mkdir(parents=True, exist_ok=True)
    entry: dict[str, object] = {
        "type": "stdio",
        "command": DEFAULT_COMMAND,
        "args": DEFAULT_ARGS,
    }
    if env_vars:
        entry["env"] = env_vars
    payload = {"mcpServers": {SERVER_ID: entry}}
    path = copilot_home / "mcp-config.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def write_pancode_config(
    project_dir: Path, *, env_vars: dict[str, str] | None = None
) -> Path:
    """Write a PanCode project ``.pancode/mcp.yaml`` declaring ``helios-mcp``."""
    pancode_dir = project_dir / ".pancode"
    pancode_dir.mkdir(parents=True, exist_ok=True)
    entry: dict[str, object] = {
        "id": SERVER_ID,
        "command": DEFAULT_COMMAND,
        "args": DEFAULT_ARGS,
    }
    if env_vars:
        entry["env"] = env_vars
    payload = {"version": 1, "servers": [entry]}
    path = pancode_dir / "mcp.yaml"
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Schema / format unit tests (always run, no host binary required)
# ---------------------------------------------------------------------------


def test_claude_config_format(tmp_path: Path) -> None:
    path = write_claude_config(tmp_path, env_vars={"HELIOS_DIR": "/tmp/helios"})
    data = json.loads(path.read_text(encoding="utf-8"))
    server = data["mcpServers"][SERVER_ID]
    assert server["type"] == "stdio"
    assert server["command"] == DEFAULT_COMMAND
    assert server["args"] == DEFAULT_ARGS
    assert server["env"] == {"HELIOS_DIR": "/tmp/helios"}


def test_codex_config_format(tmp_path: Path) -> None:
    path = write_codex_config(tmp_path / "codex_home", env_vars={"HELIOS_DIR": "/tmp/helios"})
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    server = data["mcp_servers"][SERVER_ID]
    assert server["command"] == DEFAULT_COMMAND
    assert server["args"] == DEFAULT_ARGS
    assert server["env"] == {"HELIOS_DIR": "/tmp/helios"}


def test_copilot_config_format(tmp_path: Path) -> None:
    path = write_copilot_config(tmp_path / "copilot_home", env_vars={"HELIOS_DIR": "/tmp/helios"})
    data = json.loads(path.read_text(encoding="utf-8"))
    server = data["mcpServers"][SERVER_ID]
    assert server["type"] == "stdio"
    assert server["command"] == DEFAULT_COMMAND
    assert server["args"] == DEFAULT_ARGS
    assert server["env"] == {"HELIOS_DIR": "/tmp/helios"}


def test_pancode_config_format(tmp_path: Path) -> None:
    path = write_pancode_config(tmp_path, env_vars={"HELIOS_DIR": "/tmp/helios"})
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert len(data["servers"]) == 1
    server = data["servers"][0]
    assert server["id"] == SERVER_ID
    assert server["command"] == DEFAULT_COMMAND
    assert server["args"] == DEFAULT_ARGS
    assert server["env"] == {"HELIOS_DIR": "/tmp/helios"}


# ---------------------------------------------------------------------------
# Live host CLI integration probes on scratch HOMEs (skip if binary absent)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude binary not installed")
def test_claude_lists_helios_mcp(tmp_path: Path) -> None:
    home = tmp_path / "home"
    claude_dir = tmp_path / "claude_config"
    project = tmp_path / "project"
    home.mkdir()
    claude_dir.mkdir()
    project.mkdir()

    write_claude_config(project)
    env = _base_env(home)
    env["CLAUDE_CONFIG_DIR"] = str(claude_dir)

    result = subprocess.run(
        ["claude", "mcp", "list"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, combined
    assert SERVER_ID in combined, combined


@pytest.mark.skipif(shutil.which("codex") is None, reason="codex binary not installed")
def test_codex_lists_helios_mcp(tmp_path: Path) -> None:
    home = tmp_path / "home"
    codex_home = tmp_path / "codex_home"
    home.mkdir()

    write_codex_config(codex_home)
    env = _base_env(home)
    env["CODEX_HOME"] = str(codex_home)

    result = subprocess.run(
        ["codex", "mcp", "list", "--json"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    servers = json.loads(result.stdout)
    names = [s["name"] for s in servers]
    assert SERVER_ID in names, servers
    entry = next(s for s in servers if s["name"] == SERVER_ID)
    assert entry["enabled"] is True
    assert entry["transport"]["type"] == "stdio"
    assert entry["transport"]["command"] == DEFAULT_COMMAND
    assert entry["transport"]["args"] == DEFAULT_ARGS


@pytest.mark.skipif(shutil.which("copilot") is None, reason="copilot binary not installed")
def test_copilot_lists_helios_mcp(tmp_path: Path) -> None:
    home = tmp_path / "home"
    copilot_home = tmp_path / "copilot_home"
    project = tmp_path / "project"
    home.mkdir()
    project.mkdir()

    write_copilot_config(copilot_home)
    env = _base_env(home)
    env["COPILOT_HOME"] = str(copilot_home)

    result = subprocess.run(
        ["copilot", "mcp", "list"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, combined
    assert SERVER_ID in combined, combined


@pytest.mark.skipif(shutil.which("pancode") is None, reason="pancode binary not installed")
def test_pancode_lists_helios_mcp(tmp_path: Path) -> None:
    home = tmp_path / "home"
    pancode_home = tmp_path / "pancode_home"
    project = tmp_path / "project"
    home.mkdir()
    pancode_home.mkdir()
    project.mkdir()

    write_pancode_config(project)
    env = _base_env(home)
    env["PANCODE_HOME"] = str(pancode_home)

    result = subprocess.run(
        ["pancode", "mcp", "list", "--json"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    payload = json.loads(result.stdout)
    assert payload["diagnostics"] == [], payload
    ids = [s["id"] for s in payload["servers"]]
    assert SERVER_ID in ids, payload
    entry = next(s for s in payload["servers"] if s["id"] == SERVER_ID)
    assert entry["command"] == DEFAULT_COMMAND
    assert entry["args"] == DEFAULT_ARGS
