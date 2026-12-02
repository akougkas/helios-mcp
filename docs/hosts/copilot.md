# GitHub Copilot CLI

Copilot CLI loads user MCP servers from `$COPILOT_HOME/mcp-config.json` (default `~/.copilot/mcp-config.json`) and workspace servers from `.mcp.json` or `.github/mcp.json`.

## User configuration

Add `$COPILOT_HOME/mcp-config.json`:

```json
{
  "mcpServers": {
    "helios": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "helios-mcp", "helios-mcp"],
      "env": {
        "HELIOS_AGENT": "copilot"
      }
    }
  }
}
```

Setting `HELIOS_AGENT=copilot` selects the `copilot` agent overlay in `$HELIOS_DIR/config.yaml` and `<project>/.helios.yaml`. Add `"HELIOS_DIR": "/path/to/.helios"` to `"env"` to override the default `~/.helios` directory. To run against a local checkout instead of PyPI, replace `"helios-mcp"` after `"--from"` with the checkout path.

Workspace `.mcp.json` files are skipped unless the workspace directory is listed in `trustedFolders` in `$COPILOT_HOME/config.json`.

## Verify

```bash
copilot mcp list
```

Under `User servers:`, Copilot CLI lists `helios (local)`.

## Isolated testing

Set `COPILOT_HOME` to a scratch directory under `$TMPDIR` when testing without touching `~/.copilot`.
