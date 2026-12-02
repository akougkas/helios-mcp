"""Persona resolution for Helios plugin hook scripts.

Resolves the persona through the same scope resolver the server uses
(helios_mcp.scope.resolve), so a hook records observations under the
persona the server would pick: the calling agent is claude-code, the
project is HELIOS_PROJECT or the nearest .helios.yaml
at or above the hook's cwd. With no scoped persona it falls back to
HELIOS_DIR/default_persona, then "default", as HeliosService.persona does.

hooks.json runs the hooks under `uvx --from <helios-mcp> python`, so
helios_mcp is importable. Hooks must never block, so any failure yields
the default persona.
"""

import hashlib
import json
import os
from pathlib import Path

from helios_mcp.security import SecurityError, validate_persona_name

DEFAULT_PERSONA_FILENAME = "default_persona"
FALLBACK_PERSONA = "default"
DEFAULT_AGENT = "claude-code"


def _stored_default(helios_dir: Path) -> str:
    try:
        stored = (helios_dir / DEFAULT_PERSONA_FILENAME).read_text(
            encoding="utf-8").strip()
        return validate_persona_name(stored)
    except (OSError, SecurityError):
        return FALLBACK_PERSONA


def _has_scope_file(cwd: str, helios_dir: Path) -> bool:
    """Cheap check for any file the scope resolver would read."""
    if os.environ.get("HELIOS_PROJECT", "").strip():
        return True
    if (helios_dir / "config.yaml").is_file():
        return True
    here = Path(cwd or os.getcwd()).resolve()
    return any((d / ".helios.yaml").is_file() for d in (here, *here.parents))


def _project_dir(cwd: str) -> Path | None:
    """``helios_mcp.scope.find_project``, inlined: HELIOS_PROJECT, else the
    nearest directory holding .helios.yaml at or above ``cwd``."""
    explicit = os.environ.get("HELIOS_PROJECT", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    here = Path(cwd or os.getcwd()).resolve()
    return next((d for d in (here, *here.parents)
                 if (d / ".helios.yaml").is_file()), None)


def render_key(cwd: str, persona: str) -> str:
    """The rendered-file name the server writes for this Claude Code
    session's scope, as ``helios_mcp.scope.scope_key`` computes it over
    claude-code and the resolved project path.

    Inlined with hashlib and json because SessionStart blocks the session:
    importing helios_mcp.scope here costs ~140 ms. A test pins it to
    scope_key. The agent is always claude-code, as the shipped .mcp.json and
    the ingest hook set it, whatever HELIOS_AGENT the user's shell carries.
    """
    try:
        project = _project_dir(cwd)
        digest = hashlib.sha256(json.dumps(
            [persona, DEFAULT_AGENT, str(project) if project else None]
        ).encode()).hexdigest()[:16]
        return f"{persona[:28]}-s-{digest}"
    except Exception:  # noqa: BLE001 - a hook must never block
        return persona


def resolve_persona(cwd: str, helios_dir: Path) -> str:
    """Scoped persona for the agent and project, else the stored default."""
    if not _has_scope_file(cwd, helios_dir):
        return _stored_default(helios_dir)
    try:
        # Imported only when a scope file exists: the resolver costs ~40 ms and
        # most hook events run in projects without one.
        from helios_mcp import scope as scopes

        env = os.environ
        agent = DEFAULT_AGENT
        start = Path(cwd) if cwd else None
        project = scopes.find_project(start, env)
        scoped = scopes.resolve(helios_dir, agent, project).persona
        if scoped:
            return validate_persona_name(scoped)
    except Exception:  # noqa: BLE001 - a hook must never block
        pass
    return _stored_default(helios_dir)
