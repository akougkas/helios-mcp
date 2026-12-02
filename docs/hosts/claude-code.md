# Claude Code

Claude Code loads project MCP servers from `.mcp.json` at the repository root, or from a plugin's `.mcp.json` (see `helios-plugin/.mcp.json`).

## Project configuration

Add `.mcp.json` at the root of your project:

```json
{
  "mcpServers": {
    "helios": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "helios-mcp", "helios-mcp"],
      "env": {
        "HELIOS_AGENT": "claude-code",
        "HELIOS_DIR": "${HELIOS_DIR:-}"
      }
    }
  }
}
```

Setting `HELIOS_AGENT=claude-code` selects the `claude-code` agent overlay in `$HELIOS_DIR/config.yaml` and `<project>/.helios.yaml` (if unset, Helios also falls back to `claude-code` when `CLAUDECODE=1`). To run against a local checkout instead of PyPI, set `HELIOS_SOURCE=/path/to/helios-mcp` and use `"${HELIOS_SOURCE:-helios-mcp}"` in `args` (as in `helios-plugin/.mcp.json`).

## Verify

```bash
claude mcp list
```

A new project `.mcp.json` entry appears as `Pending approval` until you approve it in an interactive `claude` session.

## Isolated testing

Set `CLAUDE_CONFIG_DIR` to a scratch directory under `$TMPDIR` when testing without touching `~/.claude`.
