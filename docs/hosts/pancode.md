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
    env:
      HELIOS_AGENT: pancode
```

Or register it from the CLI and add `env.HELIOS_AGENT: pancode` to `.pancode/mcp.yaml`:

```bash
pancode mcp add helios --scope project -- uvx --from helios-mcp helios-mcp
```

Setting `HELIOS_AGENT: pancode` selects the `pancode` agent overlay in `$HELIOS_DIR/config.yaml` and `<project>/.helios.yaml`. Add `HELIOS_DIR: /path/to/.helios` under `env:` to override the default `~/.helios` directory. To run against a local checkout instead of PyPI, pass the checkout path after `--from`.

## Verify and trust

```bash
pancode mcp list --json
```

The JSON output lists `helios` in `servers` with `diagnostics: []` and `HELIOS_AGENT` present in `env` (PanCode redacts `env` values in `list --json`). Project-scope servers require operator trust before launch; pass `--network` so `uvx` can fetch `helios-mcp` from PyPI on first launch:

```bash
pancode mcp trust helios --network
```

## Sandboxed workers and `~/.helios`

When PanCode runs a server or worker inside its OS sandbox, `~/.helios` is outside the writable workspace root. To let Helios write observations and rendered profiles under the sandbox, set `HELIOS_DIR` to a writable scratch path (or add `~/.helios` to `safety.scratchRoots` in PanCode's user `settings.yaml`).

## Isolated testing

Set `PANCODE_HOME` (or `PANCODE_CONFIG_DIR`, `PANCODE_DATA_DIR`, `PANCODE_STATE_DIR`, `PANCODE_CACHE_DIR`) to a scratch directory under `$TMPDIR` when testing without touching `~/.config/pancode`.
