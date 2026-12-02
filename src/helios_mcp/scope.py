"""Per-project and per-agent scopes: who the user wants an agent to be, here.

A user states intent in two optional YAML files that share one schema:

- ``HELIOS_DIR/config.yaml``: the user's own defaults, across projects.
- ``<project>/.helios.yaml``: what one project asks of its agents. The project
  is ``HELIOS_PROJECT`` when set, else the nearest directory at or above the
  working directory that holds a ``.helios.yaml``.

Schema (every key optional)::

    version: 1
    persona: developer          # persona to use when the caller names none
    intent: "Ship 1.0; terse, no recaps"
    weight: 0.5                 # share kept from the level below (0 = override)
    dimensions:                 # declared overlays on the persona
      narration: silent_action  # or weights: {silent_action: 3, brief_signposting: 1}
    agents:
      claude-code: {persona: ..., intent: ..., weight: ..., dimensions: ...}
      codex: {...}

The calling agent is ``HELIOS_AGENT`` (each host's MCP config sets it), else
``claude-code`` when ``CLAUDECODE=1``, else unknown. Precedence runs from the
least to the most specific: user, user agent, project, project agent. The most
specific persona wins, every intent is kept in that order, and overlays blend
in that order on top of the persona's user level.

Scopes are declared, never learned: the negotiation baseline excludes them,
so observing turns in one project never rewrites another project's overlay.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .distribution import BehavioralDistribution
from .drift import DEFAULT_CONFIG, smooth
from .profile import BehavioralProfile
from .security import validate_persona_name
from .taxonomy import list_dimensions, list_states

USER_CONFIG = "config.yaml"
PROJECT_CONFIG = ".helios.yaml"
SCHEMA = 1
DEFAULT_WEIGHT = 0.5
MAX_INTENT_CHARS = 2000
PREFERRED = 0.8
_KEYS = {"version", "persona", "intent", "weight", "dimensions", "agents"}
_AGENT_KEYS = _KEYS - {"version", "agents"}
# Keys config.yaml held before scopes (llm.py reads them).
_USER_EXTRA = {"llm"}


class ScopeError(ValueError):
    """A scope file that does not match the schema."""


@dataclass(frozen=True)
class Layer:
    """One declared level: where it came from and what it sets."""

    source: str  # "user", "user:codex", "project", "project:codex"
    persona: str | None = None
    intent: str | None = None
    weight: float = DEFAULT_WEIGHT
    dimensions: Mapping[str, BehavioralDistribution] = field(default_factory=dict)

    def profile(self) -> BehavioralProfile | None:
        if not self.dimensions:
            return None
        return BehavioralProfile(
            agent_id=f"scope:{self.source}", level="scope",
            distributions=dict(self.dimensions), inherit_weight=self.weight)


@dataclass(frozen=True)
class Scope:
    """The resolved scope for one agent in one project."""

    agent: str | None
    project: Path | None
    layers: tuple[Layer, ...] = ()

    @property
    def persona(self) -> str | None:
        for layer in reversed(self.layers):
            if layer.persona:
                return layer.persona
        return None

    @property
    def intents(self) -> list[tuple[str, str]]:
        return [(la.source, la.intent) for la in self.layers if la.intent]

    def profiles(self) -> list[BehavioralProfile]:
        return [p for p in (la.profile() for la in self.layers) if p is not None]

    def describe(self) -> dict[str, Any]:
        """JSON-ready summary. The project is named, never given as a path."""
        return {
            "agent": self.agent,
            "project": self.project.name if self.project else None,
            "persona": self.persona,
            "intents": [{"source": s, "intent": t} for s, t in self.intents],
            "layers": [{"source": la.source, "persona": la.persona,
                        "weight": la.weight,
                        "dimensions": sorted(la.dimensions)} for la in self.layers],
        }


def scope_key(persona: str, agent: str | None = None,
              project: str | None = None) -> str:
    """The storage name for ``persona`` learned in one agent and project.

    With neither, it is ``persona`` itself, so unscoped data keeps loading as
    the global aggregate. Otherwise a short digest of the three, so the name
    is a valid persona name whatever the project is called. ``project`` is
    the resolved project path, so two clones with the same name stay apart.
    """
    if not agent and not project:
        return persona
    digest = hashlib.sha256(
        json.dumps([persona, agent, project]).encode()).hexdigest()[:16]
    return f"{persona[:28]}-s-{digest}"


def detect_agent(env: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    name = (env.get("HELIOS_AGENT") or "").strip()
    if name:
        return validate_persona_name(name)
    if env.get("CLAUDECODE") == "1":
        return "claude-code"
    return None


def find_project(start: Path | None = None,
                 env: Mapping[str, str] | None = None) -> Path | None:
    env = os.environ if env is None else env
    explicit = (env.get("HELIOS_PROJECT") or "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / PROJECT_CONFIG).is_file():
            return d
    return None


def _distributions(raw: Any, where: str) -> dict[str, BehavioralDistribution]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ScopeError(f"{where}.dimensions must be a mapping")
    known = set(list_dimensions())
    out: dict[str, BehavioralDistribution] = {}
    for dim, states in raw.items():
        if dim not in known:
            raise ScopeError(f"{where}.dimensions: unknown dimension {dim!r}")
        valid = list_states(dim)
        if isinstance(states, str):
            # A bare state: strongly preferred, the rest share what is left.
            if states not in valid:
                raise ScopeError(f"{where}.dimensions.{dim}: unknown state {states!r}; "
                                 f"valid: {valid}")
            rest = (1.0 - PREFERRED) / (len(valid) - 1)
            states = {s: PREFERRED if s == states else rest for s in valid}
        if not isinstance(states, dict) or not states:
            raise ScopeError(f"{where}.dimensions.{dim} must be a state or map "
                             "states to weights")
        try:
            weights = {str(k): float(v) for k, v in states.items()}
        except (TypeError, ValueError) as exc:
            raise ScopeError(
                f"{where}.dimensions.{dim}: weights must be numbers") from exc
        bad = [k for k, v in weights.items() if not math.isfinite(v) or v < 0]
        if bad:
            raise ScopeError(f"{where}.dimensions.{dim}: weights must be finite "
                             f"and non-negative: {bad}")
        extra = set(weights) - set(valid)
        if extra:
            raise ScopeError(f"{where}.dimensions.{dim}: unknown states "
                             f"{sorted(extra)}; valid: {valid}")
        if any(w < 0 for w in weights.values()) or sum(weights.values()) <= 0:
            raise ScopeError(f"{where}.dimensions.{dim}: weights must be "
                             "non-negative with a positive sum")
        # Unlisted states get none; weights are normalized, then lifted to
        # the probability floor so no overlay is degenerate.
        total = sum(weights.values())
        probs = [weights.get(s, 0.0) / total for s in valid]
        lifted = smooth(probs, DEFAULT_CONFIG.min_prob)
        out[dim] = BehavioralDistribution(dim, dict(zip(valid, lifted, strict=True)))
    return out


def _layer(raw: Mapping[str, Any], source: str, keys: set[str]) -> Layer:
    unknown = set(raw) - keys
    if unknown:
        raise ScopeError(f"{source}: unknown keys {sorted(unknown)}")
    persona = raw.get("persona")
    if persona is not None:
        persona = validate_persona_name(str(persona))
    intent = raw.get("intent")
    if intent is not None:
        intent = str(intent).strip()
        if len(intent) > MAX_INTENT_CHARS:
            raise ScopeError(f"{source}.intent exceeds {MAX_INTENT_CHARS} characters")
    try:
        weight = float(raw.get("weight", DEFAULT_WEIGHT))
    except (TypeError, ValueError) as exc:
        raise ScopeError(f"{source}.weight must be a number") from exc
    if not 0.0 <= weight <= 1.0:
        raise ScopeError(f"{source}.weight must lie in [0, 1]")
    return Layer(source=source, persona=persona, intent=intent or None,
                 weight=weight,
                 dimensions=_distributions(raw.get("dimensions"), source))


def _validate_data(data: Any, source: str, *,
                   all_agents: bool = False) -> tuple[Layer, dict[str, Any]]:
    """Validate parsed YAML mapping ``data`` for ``source``."""
    if not isinstance(data, dict):
        raise ScopeError(f"{source}: top level must be a mapping")
    version = data.get("version", SCHEMA)
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA:
        raise ScopeError(f"{source}: unsupported version {version!r}")
    agents = data.get("agents")
    if agents is None:
        agents = {}
    elif not isinstance(agents, dict):
        raise ScopeError(f"{source}.agents must be a mapping")
    base = {k: v for k, v in data.items()
            if source != "user" or k not in _USER_EXTRA}
    base_layer = _layer(base, source, _KEYS)
    for name, entry in agents.items():
        if not isinstance(name, str) or not name.strip():
            raise ScopeError(f"{source}.agents: agent key must be a non-empty string")
        if entry is not None and not isinstance(entry, dict):
            raise ScopeError(f"{source}.agents.{name} must be a mapping")
        if all_agents or entry is not None:
            _layer(entry or {}, f"{source}:{name}", _AGENT_KEYS)
    return base_layer, agents


def load_file(path: Path, source: str,
              agent: str | None) -> list[Layer]:
    """The layers ``path`` declares for ``agent``: its base, then its agent entry."""
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ScopeError(f"{source}: invalid YAML: {exc}") from exc
    base_layer, agents = _validate_data(data, source)
    layers = [base_layer]
    if agent and agent in agents:
        entry = agents[agent] or {}
        if not isinstance(entry, dict):
            raise ScopeError(f"{source}.agents.{agent} must be a mapping")
        layers.append(_layer(entry, f"{source}:{agent}", _AGENT_KEYS))
    return [la for la in layers if la.persona or la.intent or la.dimensions]


def resolve(helios_dir: Path, agent: str | None = None,
            project: Path | None = None) -> Scope:
    layers = load_file(helios_dir / USER_CONFIG, "user", agent)
    if project is not None:
        layers += load_file(project / PROJECT_CONFIG, "project", agent)
    return Scope(agent=agent, project=project, layers=tuple(layers))


def write_entry(path: Path, agent: str | None, *, persona: str | None = None,
                intent: str | None = None, lock_dir: Path | None = None) -> None:
    """Set ``persona`` and ``intent`` at the top of ``path`` or under ``agent``."""
    from .atomic_ops import atomic_write_yaml, helios_lock

    source = "user" if path.name == USER_CONFIG else "project"
    path.parent.mkdir(parents=True, exist_ok=True)
    if lock_dir is None:
        lock_dir = (
            path.parent
            if source == "user"
            else Path(os.environ.get("HELIOS_DIR") or (Path.home() / ".helios"))
        )
    lock_dir.mkdir(parents=True, exist_ok=True)
    with helios_lock(lock_dir):
        data: dict[str, Any] = {}
        if path.is_file():
            try:
                loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                raise ScopeError(f"{source}: invalid YAML: {exc}") from exc
            if loaded is not None:
                if not isinstance(loaded, dict):
                    raise ScopeError(f"{source}: top level must be a mapping")
                data = loaded
        data.setdefault("version", SCHEMA)
        target = data
        if agent:
            agent_key = validate_persona_name(agent)
            agents = data.get("agents")
            if agents is None:
                agents = {}
                data["agents"] = agents
            elif not isinstance(agents, dict):
                raise ScopeError(f"{source}.agents must be a mapping")
            existing = agents.get(agent_key)
            if existing is None:
                existing = {}
                agents[agent_key] = existing
            elif not isinstance(existing, dict):
                raise ScopeError(f"{source}.agents.{agent_key} must be a mapping")
            target = existing
        if persona is not None:
            target["persona"] = validate_persona_name(persona)
        if intent is not None:
            target["intent"] = intent
        # Validate through the loader rules before writing.
        _validate_data(data, source, all_agents=True)
        atomic_write_yaml(path, data)
