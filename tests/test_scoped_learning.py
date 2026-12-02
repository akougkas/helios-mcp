"""Learning is kept per scope (persona, agent, project); the global persona aggregates."""
from __future__ import annotations

from pathlib import Path

import pytest

from helios_mcp.scope import scope_key
from helios_mcp.service import HeliosService
from helios_mcp.store import ObservationStore, ProposedChange, TurnObservation

PERSONA = "developer"


def _obs(i: int, persona: str = PERSONA) -> TurnObservation:
    return TurnObservation(
        persona=persona, session_id="s", turn_id=f"t{i}", timestamp=float(i),
        source="mcp",
        labels={"narration": {"silent_action": 1.0}},
    )


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("HELIOS_AGENT", "CLAUDECODE", "HELIOS_PROJECT"):
        monkeypatch.delenv(var, raising=False)


def _svc(tmp_path: Path, agent: str | None, project: str | None) -> HeliosService:
    proj = None
    if project:
        proj = tmp_path / "work" / project
        proj.mkdir(parents=True, exist_ok=True)
    return HeliosService(tmp_path / "h", agent=agent, project=proj)


def _ledger_count(tmp_path: Path, key: str) -> int:
    return ObservationStore(tmp_path / "h").count(key)


def test_two_projects_learn_independently_and_aggregate_sums(tmp_path: Path) -> None:
    a = _svc(tmp_path, None, "alpha")
    b = _svc(tmp_path, None, "beta")
    a.record([_obs(i) for i in range(3)], PERSONA)
    b.record([_obs(i + 10) for i in range(2)], PERSONA)

    ka, kb = a.key(PERSONA), b.key(PERSONA)
    assert ka and kb and ka != kb
    assert _ledger_count(tmp_path, ka) == 3
    assert _ledger_count(tmp_path, kb) == 2
    assert _ledger_count(tmp_path, PERSONA) == 5

    rows = list(ObservationStore(tmp_path / "h").iter(PERSONA))
    assert {r.project for r in rows} == {"alpha", "beta"}
    assert all("/" not in (r.project or "") for r in rows)
    # Drift is computed per scope, the aggregate over all.
    assert a.drift_report(PERSONA)["turns"] == 3
    assert b.drift_report(PERSONA)["turns"] == 2
    assert _svc(tmp_path, None, None).drift_report(PERSONA)["turns"] == 5


def test_two_agents_learn_independently(tmp_path: Path) -> None:
    x = _svc(tmp_path, "codex", None)
    y = _svc(tmp_path, "claude-code", None)
    x.record([_obs(i) for i in range(4)], PERSONA)
    y.record([_obs(i + 20) for i in range(1)], PERSONA)
    assert x.drift_report(PERSONA)["turns"] == 4
    assert y.drift_report(PERSONA)["turns"] == 1
    assert _svc(tmp_path, None, None).drift_report(PERSONA)["turns"] == 5
    rows = list(ObservationStore(tmp_path / "h").iter(PERSONA))
    assert {r.agent for r in rows} == {"codex", "claude-code"}


def test_accept_in_one_scope_leaves_other_scope_and_global(tmp_path: Path) -> None:
    a = _svc(tmp_path, None, "alpha")
    b = _svc(tmp_path, None, "beta")
    glob = _svc(tmp_path, None, None)
    before_b = b.context(PERSONA)["behavioral_context"]
    before_g = glob.context(PERSONA)["behavioral_context"]
    key = a.key(PERSONA)
    assert key
    declared = glob.negotiator.declared(PERSONA)["narration"]
    target = {st: (0.94 if st == "silent_action" else 0.06 / (len(declared) - 1))
              for st in declared}
    proposal = a.negotiator.proposals.create(
        key, {"narration": ProposedChange(declared, target, 0.5, 0.99)}, 1)
    assert a.find_proposal(PERSONA, proposal.id) is not None
    assert b.find_proposal(PERSONA, proposal.id) is None
    a.accept(PERSONA, proposal.id)
    hdir = tmp_path / "h" / "personas"
    assert (hdir / f"{a.key(PERSONA)}_user.yaml").exists()
    assert not (hdir / f"{b.key(PERSONA)}_user.yaml").exists()
    assert not (hdir / f"{PERSONA}_user.yaml").exists()
    assert a.context(PERSONA)["behavioral_context"] != before_b
    assert b.context(PERSONA)["behavioral_context"] == before_b
    assert glob.context(PERSONA)["behavioral_context"] == before_g


def test_unscoped_data_loads_as_global(tmp_path: Path) -> None:
    glob = _svc(tmp_path, None, None)
    assert glob.key(PERSONA) is None
    glob.record([_obs(i) for i in range(2)], PERSONA)
    row = next(iter(ObservationStore(tmp_path / "h").iter(PERSONA)))
    assert (row.agent, row.project) == (None, None)
    old = TurnObservation.from_dict(
        {"persona": PERSONA, "session_id": "s", "turn_id": "x", "timestamp": 1,
         "source": "mcp", "labels": {}})
    assert old.agent is None and old.project is None
    assert glob.drift_report(PERSONA)["turns"] == 2


def test_scope_key_is_valid_name_and_distinct() -> None:
    assert scope_key("p") == "p"
    keys = {scope_key("p", "a", None), scope_key("p", None, "a"),
            scope_key("p", "a", "a"), scope_key("q", "a", None)}
    assert len(keys) == 4
    assert len(scope_key("x" * 50, "a", "my project!")) <= 50


def test_ingest_is_scoped_like_record(tmp_path: Path) -> None:
    from .test_ingest import _verbose_session_with_corrections

    path = _verbose_session_with_corrections(4).write(tmp_path / "s.jsonl")
    a = _svc(tmp_path, "claude-code", "alpha")
    b = _svc(tmp_path, "codex", "beta")
    a.ingest(PERSONA, path, "s1", final=False)
    ka, kb = a.key(PERSONA), b.key(PERSONA)
    assert ka and kb
    n = _ledger_count(tmp_path, PERSONA)
    assert n > 0
    assert _ledger_count(tmp_path, ka) == n
    assert _ledger_count(tmp_path, kb) == 0
    rows = list(ObservationStore(tmp_path / "h").iter(PERSONA))
    assert {(r.agent, r.project) for r in rows} == {("claude-code", "alpha")}
    # Repeating the ingest adds nothing anywhere.
    a.ingest(PERSONA, path, "s1", final=False)
    assert _ledger_count(tmp_path, PERSONA) == n
    assert _ledger_count(tmp_path, ka) == n
    assert b.drift_report(PERSONA)["turns"] == 0


def test_same_named_clones_learn_apart(tmp_path: Path) -> None:
    one = tmp_path / "one" / "api"
    two = tmp_path / "two" / "api"
    one.mkdir(parents=True)
    two.mkdir(parents=True)
    a = HeliosService(tmp_path / "h", project=one)
    b = HeliosService(tmp_path / "h", project=two)
    assert a.key(PERSONA) != b.key(PERSONA)


def test_export_and_render_show_scoped_accept(tmp_path: Path) -> None:
    a = _svc(tmp_path, None, "alpha")
    glob = _svc(tmp_path, None, None)
    key = a.key(PERSONA)
    assert key
    declared = glob.negotiator.declared(PERSONA)["narration"]
    target = {st: (0.94 if st == "silent_action" else 0.06 / (len(declared) - 1))
              for st in declared}
    before = a.export_profile(PERSONA)["dimensions"]
    rendered_before = a.render(PERSONA).read_text()
    proposal = a.negotiator.proposals.create(
        key, {"narration": ProposedChange(declared, target, 0.5, 0.99)}, 1)
    a.accept(PERSONA, proposal.id)
    assert a.export_profile(PERSONA)["dimensions"] != before
    assert glob.export_profile(PERSONA)["dimensions"] == before
    assert a.render(PERSONA).read_text() != rendered_before


def test_renders_do_not_cross_projects(tmp_path: Path) -> None:
    import json
    import subprocess
    import sys

    hook = (Path(__file__).resolve().parent.parent / "helios-plugin" / "hooks"
            / "session-start-context.py")
    work = tmp_path / "work"
    for name, intent in (("alpha", "alpha intent"), ("beta", "beta intent")):
        (work / name).mkdir(parents=True)
        (work / name / ".helios.yaml").write_text(
            f"version: 1\nintent: {intent}\n")
    a = HeliosService(tmp_path / "h", agent="claude-code", project=work / "alpha")
    b = HeliosService(tmp_path / "h", agent="claude-code", project=work / "beta")
    pa, pb = a.render(PERSONA), b.render(PERSONA)
    assert pa != pb
    assert "alpha intent" in pa.read_text() and "beta" not in pa.read_text()
    glob = tmp_path / "h" / "rendered" / f"{PERSONA}.md"
    assert "intent" not in glob.read_text().lower().split("\n", 1)[0]
    assert "alpha intent" not in glob.read_text()
    assert "beta intent" not in glob.read_text()
    (tmp_path / "h" / "default_persona").write_text(PERSONA)

    def session(cwd: Path) -> str:
        env = {"PATH": "", "HOME": str(tmp_path), "HELIOS_DIR": str(tmp_path / "h"),
               "HELIOS_AGENT": "claude-code"}
        r = subprocess.run([sys.executable, str(hook)], input=json.dumps(
            {"cwd": str(cwd)}), capture_output=True, text=True, env=env, timeout=30)
        assert r.returncode == 0, r.stderr
        return r.stdout

    out_b = session(work / "beta")
    assert "beta intent" in out_b and "alpha intent" not in out_b
    out_a = session(work / "alpha")
    assert "alpha intent" in out_a and "beta intent" not in out_a


def test_malformed_project_file_fails_only_scope_tools(tmp_path: Path) -> None:
    from helios_mcp.scope import ScopeError

    proj = tmp_path / "work" / "bad"
    proj.mkdir(parents=True)
    (proj / ".helios.yaml").write_text("version: 1\nweight: [not, a, number]\n")
    svc = HeliosService(tmp_path / "h", agent="codex", project=proj)
    svc.record([_obs(i) for i in range(3)], PERSONA)
    svc.render(PERSONA)
    assert _ledger_count(tmp_path, PERSONA) == 3
    with pytest.raises(ScopeError):
        svc.scope()


@pytest.mark.parametrize("project", [None, "alpha"])
@pytest.mark.parametrize("persona", [PERSONA, "x" * 50])
def test_hook_render_key_matches_server(tmp_path: Path, persona: str,
                                        project: str | None,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    path = (Path(__file__).resolve().parent.parent / "helios-plugin" / "hooks"
            / "_persona.py")
    spec = importlib.util.spec_from_file_location("_persona_pin", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cwd = tmp_path / "work"
    if project:
        (cwd / project / "sub").mkdir(parents=True)
        (cwd / project / ".helios.yaml").write_text("version: 1\n")
        cwd = cwd / project / "sub"
    else:
        cwd.mkdir()
    monkeypatch.setenv("HELIOS_AGENT", "codex")  # the hook ignores the shell
    svc = HeliosService(tmp_path / "h", agent="claude-code",
                        project=(cwd.parent if project else None))
    assert mod.render_key(str(cwd), persona) == svc.key(persona)
