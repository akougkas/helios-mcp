# PanCode

PanCode loads user MCP servers from `<configDir>/mcp.yaml` (under `$PANCODE_HOME/config/mcp.yaml` or `$PANCODE_CONFIG_DIR/mcp.yaml`) and project servers from `.pancode/mcp.yaml`.

## Project configuration

Add `.pancode/mcp.yaml` at the root of your project:

```yaml
version: 1
servers:
  - id: helios
    command: uvx
    args:
      - --from
      - helios-mcp
      - helios-mcp
```

Or register it from the CLI:

```bash
pancode mcp add helios --scope project -- uvx --from helios-mcp helios-mcp
```

To run against a local checkout instead of PyPI, pass the checkout path after `--from`. Add an `env:` mapping (for example `HELIOS_DIR: /path/to/.helios`) to override the default `~/.helios` directory.

## Verify and trust

```bash
pancode mcp list --json
```

The JSON output lists `helios` in `servers` with `diagnostics: []`. Project-scope servers require operator trust before launch:

```bash
pancode mcp trust helios
```

## Isolated testing

Set `PANCODE_HOME` (or `PANCODE_CONFIG_DIR`, `PANCODE_DATA_DIR`, `PANCODE_STATE_DIR`, `PANCODE_CACHE_DIR`) to a scratch directory under `$TMPDIR` when testing without touching `~/.config/pancode`.
