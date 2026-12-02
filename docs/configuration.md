# Per-Project and Per-Agent Configuration

Helios supports layered, declarative configuration so the same behavioral genome adapts cleanly per project and per agent across Claude Code, Codex, Copilot CLI, PanCode, and any custom agent.

## Configuration files

Both files share the same YAML schema:

1. **User scope**: `$HELIOS_DIR/config.yaml` (defaults to `~/.helios/config.yaml`).
2. **Project scope**: `<project>/.helios.yaml`, discovered via the `HELIOS_PROJECT` environment variable or by walking up from the current working directory.

## Agent identification

Helios resolves the active agent id from the `HELIOS_AGENT` environment variable. If `HELIOS_AGENT` is unset and `CLAUDECODE=1` is present, Helios falls back to `claude-code`.

Standard host ids are `claude-code`, `codex`, `copilot`, and `pancode`, though any custom string key is accepted under `agents:`.

## Schema

```yaml
version: 1
persona: developer
intent: "Keep changes minimal and verified."
weight: 0.5
dimensions:
  communication_register:
    terse: 0.7
    moderate: 0.3
agents:
  claude-code:
    persona: developer
    intent: "Explain tradeoffs briefly before large refactors."
    weight: 0.5
    dimensions:
      narration:
        silent_action: 0.8
        brief_signposting: 0.2
  codex:
    intent: "Prefer direct edits and concise diffs."
    dimensions:
      interaction_agency:
        assumes_and_acts: 0.7
        offers_options: 0.3
```

Fields (all optional except `version: 1`):

- `version`: schema version, currently `1`.
- `persona`: base persona name to activate (for example `developer`, `researcher`, `writer`).
- `intent`: plain-text statement of user intent for this scope or agent.
- `weight`: blend weight (default `0.5`) applied when mixing this scope's `dimensions` into the resolved profile.
- `dimensions`: partial map of `{<dimension>: {<state>: <probability>}}` overriding or blending specific behavioral dimensions.
- `agents`: map of `{<agent_id>: {persona, intent, weight, dimensions}}` for agent-specific overlays.

## Precedence and merging

Overlays apply from least specific to most specific:

```
user < user.agents[a] < project < project.agents[a]
```

- **Persona**: the most specific declared `persona` wins.
- **Intents**: all declared `intent` entries across active layers are preserved and listed in order.
- **Dimensions**: each active layer's `dimensions` blends into the resolved distribution using its `weight`.

## Declared, never learned

Scope overlays are declarative configuration, not learned state. Drift detection and profile negotiation operate on the underlying persona's `endorsed` posterior and exclude scope overlays from the negotiation baseline.

## Example: per-project + per-agent

User `~/.helios/config.yaml`:

```yaml
version: 1
persona: developer
intent: "Be direct, cite file paths and line numbers, and verify changes."
agents:
  copilot:
    dimensions:
      communication_register:
        terse: 0.8
        moderate: 0.2
```

Project `<repo>/.helios.yaml`:

```yaml
version: 1
intent: "Preserve backward compatibility for the public CLI and MCP schema."
dimensions:
  risk_caution:
    checks_before_acting: 0.8
    acts_immediately: 0.2
agents:
  claude-code:
    intent: "Run pytest and ruff before reporting completion."
  pancode:
    persona: developer
    dimensions:
      narration:
        silent_action: 0.9
        brief_signposting: 0.1
```

When PanCode opens `<repo>` with `HELIOS_AGENT=pancode`, Helios resolves `developer`, lists both the user and project intents, applies the project's `risk_caution` overlay, and then applies `project.agents.pancode`'s `narration` overlay.
