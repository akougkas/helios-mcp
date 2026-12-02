"""Persona resolution for Helios plugin hook scripts.

Resolves the persona through the same scope resolver the server uses
(helios_mcp.scope.resolve), so a hook records observations under the
persona the server would pick: the calling agent is HELIOS_AGENT (else
claude-code), the project is HELIOS_PROJECT or the nearest .helios.yaml
at or above the hook's cwd. With no scoped persona it falls back to
HELIOS_DIR/default_persona, then "default", as HeliosService.persona does.

hooks.json runs the hooks under `uvx --from <helios-mcp> python`, so
helios_mcp is importable. Hooks must never block, so any failure yields
the default persona.
"""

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


def render_key(cwd: str, persona: str) -> str:
    """The rendered-file name the server writes for this session's scope:
    ``helios_mcp.scope.scope_key`` over HELIOS_AGENT (else claude-code) and
    the resolved project path, as ``HeliosService.key`` computes it."""
    try:
        from helios_mcp import scope as scopes

        env = os.environ
        agent = scopes.detect_agent(env) or DEFAULT_AGENT
        project = scopes.find_project(Path(cwd) if cwd else None, env)
        return scopes.scope_key(persona, agent, str(project) if project else None)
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
        agent = scopes.detect_agent(env) or DEFAULT_AGENT
        start = Path(cwd) if cwd else None
        project = scopes.find_project(start, env)
        scoped = scopes.resolve(helios_dir, agent, project).persona
        if scoped:
            return validate_persona_name(scoped)
    except Exception:  # noqa: BLE001 - a hook must never block
        pass
    return _stored_default(helios_dir)
