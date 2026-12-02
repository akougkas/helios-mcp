"""HeliosService: the one engine API behind the MCP server and the CLI.

Every public method validates the persona name before touching disk, returns
plain JSON-ready dicts, and re-renders ``rendered/<persona>.md`` whenever the
persona's resolved profile may have changed.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any, TypedDict

from . import scope as scopes
from .atomic_ops import atomic_write_text, git_commit
from .bootstrap import BootstrapManager
from .drift import DEFAULT_CONFIG, DriftAssessment, DriftConfig
from .estimator import Evidence
from .negotiation import Evaluation, Negotiator, describe
from .renderer import BehavioralRenderer
from .scope import Scope
from .security import SecurityError, persona_path, validate_persona_name
from .store import ObservationStore, TurnObservation

logger = logging.getLogger(__name__)

DEFAULT_PERSONA_FILE = "default_persona"
FALLBACK_PERSONA = "default"


class DimensionReport(TypedDict):
    divergence: float
    credibility: float
    tier: str | None
    evidence: float
    dominant_declared: str
    dominant_observed: str
    declared: dict[str, float]
    posterior_mean: dict[str, float]


class DriftReport(TypedDict):
    persona: str
    turns: int
    negotiation_recommended: bool
    proposal_id: str | None
    proposal_tier: str | None
    summary: str
    per_dimension: dict[str, str]
    endorsed: dict[str, DimensionReport]
    fingerprint: dict[str, DimensionReport]
    auto_accepted: list[str]
    cooling_down: list[str]
    explicit_only: list[str]


class ObserveReport(TypedDict):
    persona: str
    observations_added: int
    turns: int
    negotiation_recommended: bool
    proposal_id: str | None
    proposal_tier: str | None
    auto_accepted: list[str]


class DecisionReport(TypedDict):
    persona: str
    proposal_id: str
    status: str
    dimensions: list[str]
    commit: str | None
    reason: str | None


def _dimension_reports(assessment: DriftAssessment) -> dict[str, DimensionReport]:
    out: dict[str, DimensionReport] = {}
    for dim, r in assessment.dimensions.items():
        out[dim] = {
            "divergence": round(r.divergence, 5),
            "credibility": round(r.credibility, 3),
            "tier": r.tier,
            "evidence": round(r.evidence, 2),
            "dominant_declared": max(r.declared, key=r.declared.__getitem__),
            "dominant_observed": max(r.posterior_mean,
                                     key=r.posterior_mean.__getitem__),
            "declared": {s: round(p, 4) for s, p in r.declared.items()},
            "posterior_mean": {s: round(p, 4) for s, p in r.posterior_mean.items()},
        }
    return out


def _ingest_module() -> Any:
    """The observe pipeline's ingest module, or None before it is installed."""
    try:
        from . import ingest  # type: ignore[attr-defined, unused-ignore]
    except ImportError:
        return None
    return ingest


class HeliosService:
    def __init__(self, helios_dir: Path, config: DriftConfig = DEFAULT_CONFIG,
                 bootstrap: bool = True, agent: str | None = None,
                 project: Path | None = None) -> None:
        # Resolved, so paths built under it (persona_path resolves) stay
        # relative to it even when HELIOS_DIR is relative or a symlink.
        self.helios_dir = helios_dir = Path(helios_dir).resolve()
        self.config = config
        # The calling agent and project, from the host's launch environment
        # unless given. A call may still name another agent.
        self.agent = validate_persona_name(agent) if agent else scopes.detect_agent()
        self.project = (Path(project).resolve() if project is not None
                        else scopes.find_project())
        self.negotiator = Negotiator(helios_dir, config)
        self.ledger = ObservationStore(helios_dir)
        if bootstrap:
            manager = BootstrapManager(helios_dir)
            if manager.is_first_install():
                manager.bootstrap_installation()
                for persona in self.list_personas():
                    self.render(persona)

    # -- scope ---------------------------------------------------------

    def scope(self, agent: str | None = None) -> Scope:
        """The declared scope for ``agent`` (default: the calling agent)
        in this server's project."""
        who = validate_persona_name(agent) if agent else self.agent
        return scopes.resolve(self.helios_dir, who, self.project)

    def key(self, persona: str, agent: str | None = None) -> str | None:
        """Storage key of the caller's scope for ``persona``, or None when the
        caller has neither agent nor project (the global persona itself)."""
        who = validate_persona_name(agent) if agent else self.agent
        where = str(self.project) if self.project else None
        key = scopes.scope_key(persona, who, where)
        return None if key == persona else key

    def _proposal_key(self, persona: str, proposal_id: str,
                      agent: str | None) -> str | None:
        """The scope key holding ``proposal_id``, else None for the global one."""
        key = self.key(persona, agent)
        if key and self.negotiator.proposals.get(key, proposal_id) is not None:
            return key
        return None

    def find_proposal(self, persona: str, proposal_id: str,
                      agent: str | None = None) -> Any:
        """The proposal ``proposal_id``, in the caller's scope or else global."""
        key = self._proposal_key(persona, proposal_id, agent)
        return self.negotiator.proposals.get(key or persona, proposal_id)

    # -- personas ------------------------------------------------------

    def persona(self, name: str | None, agent: str | None = None) -> str:
        """Validate ``name``, else the scope's persona, else the default."""
        if name:
            return validate_persona_name(name)
        scoped = self.scope(agent).persona
        if scoped:
            return scoped
        path = self.helios_dir / DEFAULT_PERSONA_FILE
        try:
            stored = path.read_text(encoding="utf-8").strip()
        except OSError:
            return FALLBACK_PERSONA
        try:
            return validate_persona_name(stored)
        except SecurityError:
            logger.warning("ignoring invalid default persona in %s", path)
            return FALLBACK_PERSONA

    def set_default_persona(self, name: str) -> str:
        persona = validate_persona_name(name)
        atomic_write_text(self.helios_dir / DEFAULT_PERSONA_FILE, persona + "\n")
        return persona

    def list_personas(self) -> list[str]:
        personas_dir = self.helios_dir / "personas"
        return sorted(
            p.stem for p in personas_dir.glob("*.yaml")
            if not p.stem.endswith("_user")
        )

    def context(self, name: str | None, model: str | None = None,
                agent: str | None = None) -> dict[str, Any]:
        scope = self.scope(agent)
        persona = self.persona(name, agent)
        key = self.key(persona, agent)
        profile = self.negotiator.hierarchy.resolve(
            persona, overlays=scope.profiles(), learned=key)
        evidence = self.negotiator.evidence(persona, key)
        return {
            "persona": persona,
            "behavioral_context": self.render_text(persona, model, evidence, scope),
            "observation_count": evidence.turns,
            "specialization_level": profile.specialization_level,
            "scope": scope.describe(),
        }

    def render_text(self, name: str | None, model: str | None = None,
                    evidence: Evidence | None = None,
                    scope: Scope | None = None) -> str:
        """The context text, with counter-tendency blocks for ``model`` or,
        when it is unknown, for the most observed models. With ``scope``, the
        user's stated intent leads and its overlays shape the profile."""
        persona = self.persona(name)
        key = (scopes.scope_key(persona, scope.agent,
                                str(scope.project) if scope.project else None)
               if scope else None)
        key = None if key == persona else key
        profile = self.negotiator.hierarchy.resolve(
            persona, overlays=scope.profiles() if scope else (), learned=key)
        fingerprints = [(m, a) for m, _, a in
                        self.negotiator.model_fingerprints(persona, evidence, key)]
        text = BehavioralRenderer().render(profile, persona, fingerprints, model)
        if scope and scope.intents:
            where = f" in project '{scope.project.name}'" if scope.project else ""
            who = f" for {scope.agent}" if scope.agent else ""
            head = [f"Declared intent{who}{where}:"]
            head += [f"- {_intent_origin(src)}: {txt}" for src, txt in scope.intents]
            text = "\n".join(head) + "\n\n" + text
        return text

    def render(self, name: str | None, evidence: Evidence | None = None) -> Path:
        """Write the SessionStart files: ``rendered/<persona>.md`` and, for a
        scoped caller, ``rendered/<scope key>.md``.

        The persona file is the global aggregate with no scope, so it never
        carries one project's intent into another. The scope file adds this
        caller's intent, overlays and learned layer; the hook derives the same
        key and prefers it. A malformed scope file deletes any stale scope file
        and keeps only the global persona file: rendering runs after every
        evaluation and must not fail there.
        The hook does not know which model the session will run, so the files
        carry the blocks for the most observed models. Returns the file the
        caller's session reads.
        """
        persona = self.persona(name)
        rendered = self.helios_dir / "rendered"
        path = persona_path(rendered, persona, ".md")
        atomic_write_text(path, self.render_text(persona, evidence=evidence) + "\n")
        key = self.key(persona)
        if key is None:
            return path
        scoped = persona_path(rendered, key, ".md")
        try:
            scope = self.scope()
        except scopes.ScopeError as exc:
            logger.warning("not rendering scope %s: %s", key, exc)
            with contextlib.suppress(OSError):
                scoped.unlink(missing_ok=True)
            return path
        atomic_write_text(scoped, self.render_text(persona, scope=scope) + "\n")
        return scoped

    # -- observation ---------------------------------------------------

    def record(self, observations: list[TurnObservation],
               name: str | None, agent: str | None = None) -> ObserveReport:
        """Record observations under the caller's scope and in the global
        aggregate. Each row carries its scope (agent id, project name)."""
        persona = self.persona(name)
        strays = {o.persona for o in observations} - {persona}
        if strays:
            raise ValueError(f"observations for other personas: {sorted(strays)}")
        who = validate_persona_name(agent) if agent else self.agent
        project = self.project.name if self.project else None
        key = self.key(persona, agent)
        tagged = [replace(o, agent=who, project=project) for o in observations]
        # The aggregate gets every row; the scope's own ledger only its rows.
        aggregate = self.ledger.append(tagged)
        if key is None:
            return self._observe_report(persona, aggregate,
                                        self._evaluate(persona))
        added = self.ledger.append([replace(o, persona=key) for o in tagged])
        return self._observe_report(persona, added, self._evaluate(persona, key))

    def observe_messages(self, name: str | None, messages: list[dict[str, Any]],
                         session_id: str | None = None,
                         agent: str | None = None) -> ObserveReport:
        persona = self.persona(name)
        ingest = _ingest_module()
        if ingest is None:
            raise RuntimeError("the ingest pipeline (helios_mcp.ingest) is missing")
        observations = ingest.observations_from_messages(
            persona=persona, messages=messages, session_id=session_id)
        return self.record(list(observations), persona, agent)

    def ingest(self, name: str | None, transcript: Path, session_id: str,
               final: bool = False) -> ObserveReport:
        persona = self.persona(name)
        ingest = _ingest_module()
        if ingest is None:
            raise RuntimeError("the ingest pipeline (helios_mcp.ingest) is missing")
        key = self.key(persona)
        added = int(ingest.ingest_session(
            self.helios_dir, persona, transcript, session_id, final=final,
            agent=self.agent, project=self.project.name if self.project else None,
            scope_key=key))
        return self._observe_report(persona, added, self._evaluate(persona, key))

    # -- drift and negotiation -----------------------------------------

    def drift_report(self, name: str | None,
                     agent: str | None = None) -> DriftReport:
        """Current endorsed drift, fingerprint diagnostics and the pending proposal.

        Does not auto-accept, so reading a report never changes the profile.
        """
        persona = self.persona(name)
        key = self.key(persona, agent)
        evaluation = self.negotiator.evaluate(persona, auto_accept=False, key=key)
        summary, per_dim = describe(evaluation)
        return {
            "persona": persona,
            "turns": evaluation.evidence.turns,
            "negotiation_recommended": evaluation.proposal is not None,
            "proposal_id": evaluation.proposal.id if evaluation.proposal else None,
            "proposal_tier": (evaluation.proposal.tier if evaluation.proposal
                              else None),
            "summary": summary,
            "per_dimension": per_dim,
            "endorsed": _dimension_reports(evaluation.endorsed),
            "fingerprint": _dimension_reports(evaluation.fingerprint),
            "auto_accepted": evaluation.auto_accepted,
            "cooling_down": evaluation.cooling_down,
            "explicit_only": list(self.negotiator.explicit_only(persona, key)),
        }

    def accept(self, name: str | None, proposal_id: str,
               dimensions: list[str] | None = None,
               agent: str | None = None) -> DecisionReport:
        persona = self.persona(name)
        decision = self.negotiator.accept(
            persona, proposal_id, dimensions,
            key=self._proposal_key(persona, proposal_id, agent))
        self.render(persona)
        return self._decision_report(persona, decision.proposal, decision.commit)

    def reject(self, name: str | None, proposal_id: str, reason: str = "",
               dimensions: list[str] | None = None,
               agent: str | None = None) -> DecisionReport:
        persona = self.persona(name)
        decision = self.negotiator.reject(
            persona, proposal_id, reason, dimensions,
            key=self._proposal_key(persona, proposal_id, agent))
        return self._decision_report(persona, decision.proposal, decision.commit)

    # -- import and export ---------------------------------------------

    def import_profile(self, source: Path, name: str | None = None,
                       fmt: str = "auto", content: str | None = None) -> dict[str, Any]:
        """Import ``source``, or ``content`` already read from it."""
        from .importer import import_from_markdown

        if name:
            validate_persona_name(name)
        profile = import_from_markdown(source, format=fmt,
                                       helios_dir=self.helios_dir,
                                       content=content)
        persona = validate_persona_name(name or profile.agent_id)
        profile.agent_id = persona
        profile.declared_dimensions = profile.projected_dimensions()
        out = persona_path(self.helios_dir / "personas", persona, ".yaml")
        profile.save(out)
        commit = git_commit(self.helios_dir, [out],
                            f"{persona}: imported from {source.name}")
        self.render(persona)
        return {
            "persona": persona,
            # File name and a HELIOS_DIR-relative path, so a result never
            # discloses where the source or the profile live on disk.
            "source": source.name,
            "saved_to": out.relative_to(self.helios_dir).as_posix(),
            "commit": commit,
            "distributions": {
                dim: {"dominant": d.most_likely(),
                      "entropy": round(d.normalized_entropy(), 3)}
                for dim, d in profile.distributions.items()
            },
        }

    def export_profile(self, name: str | None, fmt: str = "yaml",
                       dimensions: list[str] | None = None) -> dict[str, Any]:
        from .exporter import export_dimensions, export_soulspec

        persona = self.persona(name)
        profile = self.negotiator.hierarchy.resolve(
            persona, learned=self.key(persona))
        if fmt == "soulspec":
            return {"persona": persona, "format": fmt,
                    "content": export_soulspec(profile)}
        if fmt not in ("yaml", "json"):
            raise ValueError(f"unknown export format {fmt!r}")
        exported = export_dimensions(profile, dimensions)
        return {"persona": persona, "format": fmt,
                "agent_id": exported["agent_id"], "level": exported["level"],
                "dimensions": exported["dimensions"]}

    # ------------------------------------------------------------------

    def _evaluate(self, persona: str, key: str | None = None) -> Evaluation:
        evaluation = self.negotiator.evaluate(persona, key=key)
        # New turns move the per-model fingerprints even when the profile holds.
        # The hook file is the global persona's, so it is built from the
        # aggregate ledger, not the scope's.
        self.render(persona, evaluation.evidence if key is None else None)
        return evaluation

    @staticmethod
    def _observe_report(persona: str, added: int,
                        evaluation: Evaluation) -> ObserveReport:
        return {
            "persona": persona,
            "observations_added": added,
            "turns": evaluation.evidence.turns,
            "negotiation_recommended": evaluation.proposal is not None,
            "proposal_id": evaluation.proposal.id if evaluation.proposal else None,
            "proposal_tier": (evaluation.proposal.tier if evaluation.proposal
                              else None),
            "auto_accepted": evaluation.auto_accepted,
        }

    @staticmethod
    def _decision_report(persona: str, proposal: Any,
                         commit: str | None) -> DecisionReport:
        return {
            "persona": persona,
            "proposal_id": proposal.id,
            "status": proposal.status,
            "dimensions": list(proposal.decided_dimensions),
            "commit": commit,
            "reason": proposal.reason,
        }


def _intent_origin(source: str) -> str:
    """Say where a declared intent came from: the user's own config or a project file.

    A project file is shared with the repository, so its intent is not the
    user's own statement and must not be presented as one.
    """
    base, _, agent = source.partition(":")
    where = "user config (stated by the user)" if base == "user" else (
        "project file .helios.yaml (set by the project, not the user)")
    return f"{where}, agent {agent}" if agent else where
