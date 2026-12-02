# Contributing to Helios

## Setup

Install dependencies with [uv](https://docs.astral.sh/uv/):

```bash
uv sync
```

## Running the test suite

```bash
uv run --frozen pytest
```

## Linting and type checking

```bash
uv run ruff check .
uv run mypy src
```

## Skills

`src/helios_mcp/skills/<name>/SKILL.md` is the one source for Helios's skills;
the server serves those files over MCP. The copies other installs read are
derived from it, and `tests/test_plugin_structure.py` fails when they drift:

- `helios-skill/SKILL.md` is the canonical `helios-mcp` skill, byte for byte.
- `helios-plugin/skills/helios/SKILL.md` is the canonical skill with
  `mcp__helios__` replaced by `mcp__plugin_helios_helios__`, the name a
  plugin-loaded server's tools carry.
- `helios-plugin/agents/helios-observer.md` is the canonical
  `helios-observer` skill, byte for byte.

Edit the canonical file, then regenerate the copies:

```bash
cp src/helios_mcp/skills/helios/SKILL.md helios-skill/SKILL.md
sed 's/mcp__helios__/mcp__plugin_helios_helios__/g' \
  src/helios_mcp/skills/helios/SKILL.md > helios-plugin/skills/helios/SKILL.md
cp src/helios_mcp/skills/helios-observer/SKILL.md helios-plugin/agents/helios-observer.md
```

## Pre-commit hooks

Install the git hooks so ruff and the standard hygiene checks run automatically before each commit:

```bash
uvx pre-commit install
```
