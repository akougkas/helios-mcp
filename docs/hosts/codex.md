# Codex

Codex loads MCP servers from `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`).

## Configuration

Add a `[mcp_servers.helios]` table to `$CODEX_HOME/config.toml`:

```toml
[mcp_servers.helios]
command = "uvx"
args = ["--from", "helios-mcp", "helios-mcp"]

[mcp_servers.helios.env]
HELIOS_AGENT = "codex"
```

Setting `HELIOS_AGENT = "codex"` selects the `codex` agent overlay in `$HELIOS_DIR/config.yaml` and `<project>/.helios.yaml`. Add `HELIOS_DIR = "/path/to/.helios"` under `[mcp_servers.helios.env]` to override the default `~/.helios` directory. To run against a local checkout instead of PyPI, replace `"helios-mcp"` after `"--from"` with the checkout path.

## Verify

```bash
codex mcp list --json
```

The JSON output includes an entry with `"name": "helios"`, `"enabled": true`, `"transport.type": "stdio"`, and `"transport.env.HELIOS_AGENT": "codex"`.

## Isolated testing

Set `CODEX_HOME` to a scratch directory under `$TMPDIR` when testing without touching `~/.codex`.
