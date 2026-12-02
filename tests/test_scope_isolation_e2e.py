"""End-to-end proofs for per-project SessionStart isolation (N1) and malformed scope resilience (N2).

All tests run on isolated scratch ``HOME`` and ``HELIOS_DIR`` directories under
pytest's ``tmp_path`` (resolved under ``TMPDIR``), never touching real user
state.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from helios_mcp.service import HeliosService

from .transcript_fixtures import TranscriptBuilder

REPO_ROOT = Path(__file__).resolve().parent.parent
SESSION_START_HOOK = REPO_ROOT / "helios-plugin" / "hooks" / "session-start-context.py"

SAMPLE_MESSAGES = [
    {"role": "user", "content": "Check the parser module."},
    {"role": "assistant", "content": "Checked parser.py; line 42 handles EOF cleanly."},
    {"role": "user", "content": "Thanks, next file."},
]


def _uv_bin() -> str:
    uv_bin = shutil.which("uv")
    assert uv_bin is not None, "uv binary must be on PATH"
    return uv_bin


def _isolated_env(home: Path, helios_dir: Path, *, agent: str = "claude-code") -> dict[str, str]:
    """Build a clean environment rooted at scratch ``home`` and ``helios_dir``."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("HELIOS_") and k != "CLAUDECODE"
    }
    env["HOME"] = str(home)
    env["HELIOS_DIR"] = str(helios_dir)
    env["HELIOS_AGENT"] = agent
    env["HELIOS_LLM"] = "0"
    env["UV_OFFLINE"] = "1"
    if agent == "claude-code":
        env["CLAUDECODE"] = "1"
    return env


def _run_session_start_hook(project_dir: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    payload = json.dumps({"cwd": str(project_dir), "session_id": f"sess-{project_dir.name}"})
    return subprocess.run(
        [_uv_bin(), "run", "--no-sync", "--project", str(REPO_ROOT), "python", str(SESSION_START_HOOK)],
        input=payload,
        cwd=str(project_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _extract_tool_json(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return dict(structured)
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return dict(json.loads(text))
    raise AssertionError(f"No JSON content in tool result: {result!r}")


def test_session_start_hook_isolates_project_intents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two projects with different .helios.yaml intents must not leak across SessionStart hooks."""
    home = tmp_path / "home"
    helios_dir = tmp_path / "helios_home"
    project_a = tmp_path / "project-alpha"
    project_b = tmp_path / "project-beta"
    for d in (home, project_a, project_b):
        d.mkdir(parents=True)

    intent_a = "ALPHA_ONLY_INTENT: cite Alpha protocol sections."
    intent_b = "BETA_ONLY_INTENT: cite Beta protocol sections."
    (project_a / ".helios.yaml").write_text(
        f'version: 1\npersona: developer\nintent: "{intent_a}"\n', encoding="utf-8"
    )
    (project_b / ".helios.yaml").write_text(
        f'version: 1\npersona: developer\nintent: "{intent_b}"\n', encoding="utf-8"
    )

    monkeypatch.setenv("HELIOS_LLM", "0")
    monkeypatch.delenv("HELIOS_PROJECT", raising=False)
    monkeypatch.delenv("HELIOS_AGENT", raising=False)

    # Render both projects' contexts via real observations (A first, then B).
    svc_a = HeliosService(helios_dir, agent="claude-code", project=project_a)
    svc_a.observe_messages("developer", SAMPLE_MESSAGES, session_id="sess-alpha")

    svc_b = HeliosService(helios_dir, agent="claude-code", project=project_b)
    svc_b.observe_messages("developer", SAMPLE_MESSAGES, session_id="sess-beta")

    env = _isolated_env(home, helios_dir, agent="claude-code")

    res_a = _run_session_start_hook(project_a, env)
    assert res_a.returncode == 0, res_a.stderr
    assert intent_a in res_a.stdout, f"Project A missing its own intent:\n{res_a.stdout}"
    assert intent_b not in res_a.stdout, f"Project B intent leaked into Project A:\n{res_a.stdout}"

    res_b = _run_session_start_hook(project_b, env)
    assert res_b.returncode == 0, res_b.stderr
    assert intent_b in res_b.stdout, f"Project B missing its own intent:\n{res_b.stdout}"
    assert intent_a not in res_b.stdout, f"Project A intent leaked into Project B:\n{res_b.stdout}"


@pytest.mark.parametrize(
    "bad_yaml",
    [
        pytest.param("version: 1\nintent: [unterminated\n", id="invalid-yaml"),
        pytest.param("version: 99\nintent: bogus\n", id="unsupported-version"),
    ],
)
async def test_malformed_project_scope_does_not_break_server_record_or_ingest(
    tmp_path: Path, bad_yaml: str
) -> None:
    """With a malformed .helios.yaml, server start, record and ingest succeed; scope tools report the error."""
    home = tmp_path / "home"
    helios_dir = tmp_path / "helios_home"
    bad_project = tmp_path / "broken-project"
    home.mkdir()
    bad_project.mkdir()
    (bad_project / ".helios.yaml").write_text(bad_yaml, encoding="utf-8")

    env = _isolated_env(home, helios_dir, agent="claude-code")
    uv_bin = _uv_bin()
    params = StdioServerParameters(
        command=uv_bin,
        args=["run", "--no-sync", "--project", str(REPO_ROOT), "helios-mcp"],
        env=env,
        cwd=str(bad_project),
    )

    async with (
        stdio_client(params) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()

        # Recording observations must still work despite malformed .helios.yaml.
        obs_res = await session.call_tool(
            "observe_interaction",
            {
                "persona_name": "developer",
                "session_id": "sess-malformed-1",
                "messages": SAMPLE_MESSAGES,
            },
        )
        assert not obs_res.is_error, obs_res
        obs = _extract_tool_json(obs_res)
        assert obs["persona"] == "developer"
        assert obs["observations_added"] >= 1

        # Scope tools must surface the ScopeError cleanly.
        scope_res = await session.call_tool("get_scope", {})
        assert scope_res.is_error, f"Expected get_scope error, got: {scope_res}"
        ctx_res = await session.call_tool("get_behavioral_context", {})
        assert ctx_res.is_error, f"Expected get_behavioral_context error, got: {ctx_res}"

    # Transcript ingest via CLI must also succeed in the malformed project dir.
    builder = TranscriptBuilder()
    builder.prompt("Check parser.py.")
    builder.say("Parser line 42 is clean.")
    builder.prompt("Great, moving on.")
    transcript = builder.write(tmp_path / "transcript.jsonl")

    ingest_res = subprocess.run(
        [
            uv_bin,
            "run",
            "--no-sync",
            "--project",
            str(REPO_ROOT),
            "helios-mcp",
            "ingest",
            "--persona",
            "developer",
            "--session-id",
            "sess-malformed-ingest",
            "--transcript",
            str(transcript),
            "--helios-dir",
            str(helios_dir),
        ],
        cwd=str(bad_project),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert ingest_res.returncode == 0, f"{ingest_res.stdout}\n{ingest_res.stderr}"

    # Scope CLI must report the ScopeError cleanly without a traceback.
    scope_cli = subprocess.run(
        [
            uv_bin,
            "run",
            "--no-sync",
            "--project",
            str(REPO_ROOT),
            "helios-mcp",
            "scope",
            "show",
            "--helios-dir",
            str(helios_dir),
        ],
        cwd=str(bad_project),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    combined = f"{scope_cli.stdout}\n{scope_cli.stderr}"
    assert scope_cli.returncode != 0, combined
    assert "Traceback" not in combined, combined
