"""Per-project and per-agent scopes: schema, precedence, blending, surfaces."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from helios_mcp import scope as scopes
from helios_mcp.cli import main
from helios_mcp.scope import PROJECT_CONFIG, USER_CONFIG, ScopeError
from helios_mcp.security import SecurityError
from helios_mcp.service import HeliosService


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    for var in ("HELIOS_AGENT", "HELIOS_PROJECT", "CLAUDECODE"):
        monkeypatch.delenv(var, raising=False)
    helios = tmp_path / "helios"
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.chdir(project)
    return helios, project


def _write(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _svc(helios: Path, project: Path, agent: str | None) -> HeliosService:
    return HeliosService(helios, agent=agent, project=project)


# -- detection ----------------------------------------------------------------


def test_detect_agent_prefers_helios_agent() -> None:
    assert scopes.detect_agent({"HELIOS_AGENT": "codex", "CLAUDECODE": "1"}) == "codex"
    assert scopes.detect_agent({"CLAUDECODE": "1"}) == "claude-code"
    assert scopes.detect_agent({}) is None


def test_detect_agent_rejects_unsafe_names() -> None:
    with pytest.raises(SecurityError):
        scopes.detect_agent({"HELIOS_AGENT": "../etc"})


def test_find_project_walks_up(tmp_path: Path) -> None:
    (tmp_path / PROJECT_CONFIG).write_text("version: 1\n")
    deep = tmp_path / "a" / "b"
    deep.mkdir(parents=True)
    assert scopes.find_project(deep, env={}) == tmp_path.resolve()
    assert scopes.find_project(deep, env={"HELIOS_PROJECT": str(deep)}) == deep.resolve()


def test_find_project_none_without_file(tmp_path: Path) -> None:
    assert scopes.find_project(tmp_path, env={}) is None


# -- schema -------------------------------------------------------------------


@pytest.mark.parametrize("data, message", [
    ({"version": 2}, "unsupported version"),
    ({"bogus": 1}, "unknown keys"),
    ({"weight": 2}, "weight"),
    ({"dimensions": {"nope": "x"}}, "unknown dimension"),
    ({"dimensions": {"narration": "loud"}}, "unknown state"),
    ({"dimensions": {"narration": {"loud": 1}}}, "unknown states"),
    ({"dimensions": {"narration": {"silent_action": -1}}}, "non-negative"),
    ({"agents": {"codex": {"version": 1}}}, "unknown keys"),
    ({"persona": "../x"}, "."),
])
def test_invalid_files_are_rejected(env: tuple[Path, Path], data: dict,
                                    message: str) -> None:
    helios, project = env
    _write(project / PROJECT_CONFIG, data)
    with pytest.raises((ScopeError, SecurityError), match=message):
        scopes.resolve(helios, "codex", project)


def test_user_config_keeps_its_llm_key(env: tuple[Path, Path]) -> None:
    helios, project = env
    helios.mkdir()
    _write(helios / USER_CONFIG, {"llm": False, "intent": "be brief"})
    assert scopes.resolve(helios, None, project).intents == [("user", "be brief")]


def test_partial_and_bare_states_normalize(env: tuple[Path, Path]) -> None:
    helios, project = env
    _write(project / PROJECT_CONFIG, {"dimensions": {
        "narration": "silent_action",
        "structure": {"prose": 3, "light_structure": 1}}})
    layer = scopes.resolve(helios, None, project).layers[0]
    narration = layer.dimensions["narration"]
    assert narration.most_likely() == "silent_action"
    assert narration["silent_action"] == pytest.approx(0.8, abs=0.02)
    structure = layer.dimensions["structure"]
    assert sum(structure.probs) == pytest.approx(1.0)
    assert structure["prose"] > structure["light_structure"] > 0
    assert structure["heavy_structure"] > 0  # lifted to the floor


# -- precedence ---------------------------------------------------------------


def _layered(helios: Path, project: Path) -> None:
    helios.mkdir(exist_ok=True)
    _write(helios / USER_CONFIG, {
        "persona": "writer", "intent": "user wide",
        "agents": {"codex": {"persona": "researcher", "intent": "user codex"}}})
    _write(project / PROJECT_CONFIG, {
        "persona": "developer", "intent": "project wide",
        "agents": {"codex": {"intent": "project codex"},
                   "copilot": {"persona": "writer"}}})


def test_precedence_and_intents(env: tuple[Path, Path]) -> None:
    helios, project = env
    _layered(helios, project)
    codex = scopes.resolve(helios, "codex", project)
    assert [la.source for la in codex.layers] == [
        "user", "user:codex", "project", "project:codex"]
    # project top level beats the user's codex entry
    assert codex.persona == "developer"
    assert [t for _, t in codex.intents] == [
        "user wide", "user codex", "project wide", "project codex"]
    assert scopes.resolve(helios, "copilot", project).persona == "writer"
    # another agent sees no codex entries
    assert "user codex" not in [t for _, t in
                                scopes.resolve(helios, "pancode", project).intents]


def test_describe_names_project_without_path(env: tuple[Path, Path]) -> None:
    helios, project = env
    _layered(helios, project)
    desc = scopes.resolve(helios, "codex", project).describe()
    assert desc["project"] == "proj"
    assert str(project) not in json.dumps(desc)


# -- service ------------------------------------------------------------------


def test_service_persona_follows_scope_but_explicit_wins(
        env: tuple[Path, Path]) -> None:
    helios, project = env
    svc = _svc(helios, project, "codex")
    _layered(helios, project)
    assert svc.persona(None) == "developer"
    assert svc.persona("writer") == "writer"
    assert svc.persona(None, agent="copilot") == "writer"


def test_context_leads_with_intent_and_applies_overlay(
        env: tuple[Path, Path]) -> None:
    helios, project = env
    svc = _svc(helios, project, "codex")
    before = svc.negotiator.hierarchy.resolve("developer")
    _write(project / PROJECT_CONFIG, {
        "persona": "developer",
        "agents": {"codex": {"intent": "ship the release", "weight": 0.0,
                             "dimensions": {"narration": "narrates_and_recaps"}}}})
    ctx = svc.context(None)
    text = ctx["behavioral_context"]
    assert text.startswith("Declared intent for codex in project 'proj'")
    assert ("- project file .helios.yaml (set by the project, not the user), "
            "agent codex: ship the release") in text
    assert "stated by the user" not in text
    assert ctx["scope"]["agent"] == "codex"
    after = svc.negotiator.hierarchy.resolve(
        "developer", overlays=svc.scope().profiles())
    assert before.distributions["narration"].most_likely() != "narrates_and_recaps"
    assert after.distributions["narration"].most_likely() == "narrates_and_recaps"
    # identity of the persona survives the overlay
    assert after.agent_id == before.agent_id
    assert after.specialization_level == before.specialization_level


def test_learning_baseline_excludes_scope(env: tuple[Path, Path]) -> None:
    helios, project = env
    svc = _svc(helios, project, "codex")
    baseline = svc.negotiator.hierarchy.resolve("developer", include_session=False)
    _write(project / PROJECT_CONFIG, {"dimensions": {"narration": "narrates_and_recaps"},
                                      "weight": 0.0})
    again = svc.negotiator.hierarchy.resolve("developer", include_session=False)
    assert again.distributions["narration"] == baseline.distributions["narration"]


def test_no_scope_leaves_context_unchanged(env: tuple[Path, Path]) -> None:
    helios, project = env
    svc = _svc(helios, project, None)
    text = svc.context("developer")["behavioral_context"]
    assert not text.startswith("User intent")


# -- CLI ----------------------------------------------------------------------


def test_cli_set_then_show(env: tuple[Path, Path]) -> None:
    helios, project = env
    runner = CliRunner()
    base = ["--helios-dir", str(helios), "scope"]
    r = runner.invoke(main, [*base, "set", "--project", str(project), "--agent", "codex",
                             "--persona", "researcher", "--intent", "cite sources"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(main, [*base, "set", "--user", "--intent", "be candid"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(main, [*base, "show", "--agent", "codex",
                             "--project", str(project)])
    assert r.exit_code == 0, r.output
    shown = json.loads(r.output)
    assert shown["persona"] == "researcher"
    assert [i["intent"] for i in shown["intents"]] == ["be candid", "cite sources"]


def test_cli_set_rejects_bad_persona(env: tuple[Path, Path]) -> None:
    helios, project = env
    r = CliRunner().invoke(main, ["--helios-dir", str(helios), "scope", "set",
                                  "--project", str(project), "--persona", "../x"])
    assert r.exit_code != 0
    assert not (project / PROJECT_CONFIG).exists()


def test_cli_show_reports_bad_file(env: tuple[Path, Path]) -> None:
    helios, project = env
    (project / PROJECT_CONFIG).write_text("version: 9\n")
    r = CliRunner().invoke(main, ["--helios-dir", str(helios), "scope", "show",
                                  "--project", str(project)])
    assert r.exit_code != 0
    assert "unsupported version" in r.output


# -- MCP ----------------------------------------------------------------------


async def test_mcp_get_scope_and_context(env: tuple[Path, Path],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from helios_mcp.server import create_server

    helios, project = env
    monkeypatch.setenv("HELIOS_AGENT", "copilot")
    monkeypatch.setenv("HELIOS_PROJECT", str(project))
    _write(project / PROJECT_CONFIG, {
        "agents": {"copilot": {"persona": "writer", "intent": "plain words"},
                   "codex": {"persona": "researcher"}}})
    server = await create_server(helios, import_root=project)
    scope = await server.call_tool("get_scope", {})
    scope_data = scope[1] if isinstance(scope, tuple) else scope.structured_content
    assert scope_data["agent"] == "copilot"
    assert scope_data["persona"] == "writer"
    other = await server.call_tool("get_scope", {"agent": "codex"})
    other_data = other[1] if isinstance(other, tuple) else other.structured_content
    assert other_data["persona"] == "researcher"
    ctx = await server.call_tool("get_behavioral_context", {})
    ctx_data = ctx[1] if isinstance(ctx, tuple) else ctx.structured_content
    assert ctx_data["persona"] == "writer"
    assert "plain words" in ctx_data["behavioral_context"]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0])
def test_non_finite_or_negative_weights_rejected(bad: float) -> None:
    from helios_mcp.scope import ScopeError, _distributions

    with pytest.raises(ScopeError):
        _distributions({"narration": {"silent_action": bad}}, "t")


def test_cli_set_without_project_targets_nearest_project(
        env: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    helios, _ = env
    proj = helios.parent / "nearproj"
    sub = proj / "a" / "b"
    sub.mkdir(parents=True)
    (proj / ".helios.yaml").write_text("version: 1\n")
    monkeypatch.delenv("HELIOS_PROJECT", raising=False)
    monkeypatch.chdir(sub)
    r = CliRunner().invoke(main, ["--helios-dir", str(helios), "scope", "set",
                                  "--intent", "near"])
    assert r.exit_code == 0, r.output
    assert "near" in (proj / ".helios.yaml").read_text()
    assert not (sub / ".helios.yaml").exists()


@pytest.mark.parametrize(
    ("raw", "agent", "expected"),
    [
        ("- a\n- b\n", None, "top level must be a mapping"),
        ("agents:\n  codex: hello\n", "codex", "agents.codex must be a mapping"),
        ("version: 2\n", None, "unsupported version"),
        ("llm:\n  provider: x\n", None, "unknown keys"),
    ],
)
def test_write_entry_rejects_malformed_existing(
    tmp_path: Path, raw: str, agent: str | None, expected: str
) -> None:
    from click.testing import CliRunner

    from helios_mcp.cli import main
    from helios_mcp.scope import ScopeError, write_entry

    path = tmp_path / PROJECT_CONFIG
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ScopeError, match=expected):
        write_entry(path, agent, intent="new")
    # CLI surfaces ScopeError as ClickException, never a traceback.
    args = ["scope", "set", "--project", str(tmp_path), "--intent", "new"]
    if agent:
        args += ["--agent", agent]
    res = CliRunner().invoke(main, args)
    assert res.exit_code != 0
    assert expected in res.output
    assert "Traceback" not in res.output


def test_write_entry_handles_null_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from helios_mcp.scope import load_file, write_entry

    helios_dir = tmp_path / "helios_home"
    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    monkeypatch.setenv("HELIOS_DIR", str(helios_dir))
    path = project_dir / PROJECT_CONFIG
    path.write_text("version: 1\nagents: null\n", encoding="utf-8")
    write_entry(path, "codex", intent="direct")
    layers = load_file(path, "project", "codex")
    assert any(la.source == "project:codex" and la.intent == "direct" for la in layers)
    assert not (project_dir / "helios_mcp.lock").exists()


def test_load_file_rejects_bool_version_and_unknown_agent_keys(tmp_path: Path) -> None:
    from helios_mcp.scope import ScopeError, load_file

    bool_ver = tmp_path / "bool.yaml"
    bool_ver.write_text("version: true\nintent: hi\n", encoding="utf-8")
    with pytest.raises(ScopeError, match="unsupported version"):
        load_file(bool_ver, "project", "codex")

    bad_key = tmp_path / "bad_agent_key.yaml"
    bad_key.write_text(
        "version: 1\nagents:\n  other:\n    bogus: 1\n", encoding="utf-8"
    )
    with pytest.raises(ScopeError, match="unknown keys"):
        load_file(bad_key, "project", "codex")


def test_cli_scope_set_rerenders_scoped_file(env: tuple[Path, Path]) -> None:
    from helios_mcp.scope import scope_key

    helios, project = env
    runner = CliRunner()
    key = scope_key("developer", "claude-code", str(project.resolve()))
    rendered = helios / "rendered" / f"{key}.md"

    r1 = runner.invoke(
        main,
        [
            "--helios-dir", str(helios), "scope", "set",
            "--project", str(project), "--agent", "claude-code",
            "--persona", "developer", "--intent", "First scoped intent",
        ],
    )
    assert r1.exit_code == 0, r1.output
    assert rendered.is_file()
    assert "First scoped intent" in rendered.read_text(encoding="utf-8")

    r2 = runner.invoke(
        main,
        [
            "--helios-dir", str(helios), "scope", "set",
            "--project", str(project), "--agent", "claude-code",
            "--intent", "Updated scoped intent",
        ],
    )
    assert r2.exit_code == 0, r2.output
    content = rendered.read_text(encoding="utf-8")
    assert "Updated scoped intent" in content
    assert "First scoped intent" not in content


def test_render_deletes_stale_scoped_file_on_scope_error(env: tuple[Path, Path]) -> None:
    from helios_mcp.scope import scope_key

    helios, project = env
    (project / PROJECT_CONFIG).write_text(
        'version: 1\npersona: developer\nintent: "Valid before break"\n',
        encoding="utf-8",
    )
    svc = _svc(helios, project, "claude-code")
    key = scope_key("developer", "claude-code", str(project.resolve()))
    scoped_path = svc.render("developer")
    assert scoped_path == helios / "rendered" / f"{key}.md"
    assert scoped_path.is_file()
    assert "Valid before break" in scoped_path.read_text(encoding="utf-8")

    # Break the project scope file; re-rendering must delete the stale scoped file.
    (project / PROJECT_CONFIG).write_text("version: 99\n", encoding="utf-8")
    fallback = svc.render("developer")
    assert fallback == helios / "rendered" / "developer.md"
    assert fallback.is_file()
    assert not scoped_path.exists()




def test_cli_scope_set_from_plain_terminal_refreshes_claude_code(
        env: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from helios_mcp.scope import scope_key

    helios, project = env
    monkeypatch.delenv("HELIOS_AGENT", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("HELIOS_PROJECT", raising=False)
    rendered = (helios / "rendered"
                / f"{scope_key('developer', 'claude-code', str(project.resolve()))}.md")
    runner = CliRunner()
    base = ["--helios-dir", str(helios), "scope", "set"]
    r = runner.invoke(main, [*base, "--project", str(project), "--persona", "developer",
                             "--intent", "plain terminal intent"])
    assert r.exit_code == 0, r.output
    assert "plain terminal intent" in rendered.read_text(encoding="utf-8")
    # A user-level change from inside the project refreshes that project's file.
    monkeypatch.chdir(project)
    r = runner.invoke(main, [*base, "--user", "--intent", "user level intent"])
    assert r.exit_code == 0, r.output
    assert "user level intent" in rendered.read_text(encoding="utf-8")
