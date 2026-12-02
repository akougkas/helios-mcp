# Codex

Codex loads MCP servers from `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`).

## Configuration

Add a `[mcp_servers.helios]` table to `$CODEX_HOME/config.toml`:

```toml
[mcp_servers.helios]
command = "uvx"
args = ["--from", "helios-mcp", "helios-mcp"]

[mcp_servers.helios.env]
HELIOS_DIR = "/path/to/.helios"
```

To run against a local checkout instead of PyPI, replace `"helios-mcp"` after `"--from"` with the checkout path. Omit `[mcp_servers.helios.env]` to use the default `~/.helios` directory.

## Verify

```bash
codex mcp list --json
```

The JSON output includes an entry with `"name": "helios"`, `"enabled": true`, and `"transport.type": "stdio"`.

## Isolated testing

Set `CODEX_HOME` to a scratch directory under `$TMPDIR` when testing without touching `~/.codex`.
