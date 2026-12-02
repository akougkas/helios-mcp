# Changelog

## 0.6.0 (2026-12-02)

- Upgrading from `panmind` 0.5.0: your data lives in `~/.panmind` (or the
  `PANMIND_DIR` you set), and Helios now reads `~/.helios` (or `HELIOS_DIR`).
  Nothing moves it for you. Before your first Helios launch (when `~/.helios`
  does not exist yet; otherwise `mv` nests `~/.panmind` inside it), move it by
  hand: `mv ~/.panmind ~/.helios`, rename any `PANMIND_*` variables in your
  shell and MCP host configs to `HELIOS_*`, and replace the `panmind` server
  entry with the `helios` one from `docs/hosts/`. The directory is a git
  repository, so its history comes along.
- Helios is back as `helios-mcp` (repo `akougkas/helios-mcp`): the PanMind
  rename and retirement are undone. Module `helios_mcp`, CLI `helios-mcp`,
  MCP server and skill `helios`, `HELIOS_*` variables and `~/.helios`.
- Per-project and per-agent scopes: `HELIOS_DIR/config.yaml` and
  `<project>/.helios.yaml` set the persona, the user's intent and dimension
  overlays, with `agents.<id>` entries selected by `HELIOS_AGENT`. New
  `get_scope` tool; `get_behavioral_context` takes `agent` and returns the
  scope; `helios-mcp scope show|set`.
- Learning is per scope: each observation records its agent id and project,
  and the learned layer (drift, proposals and accepted changes) is keyed by
  persona, agent id and the resolved project path so clones with the same
  directory name stay separate. The global persona stays the aggregate of
  every scope, and existing unscoped data loads as that aggregate with no
  migration. `get_behavioral_context`, `observe_interaction` and transcript
  `ingest` all use the caller's scope.
- Host guides for Claude Code, Codex, Copilot CLI and PanCode, proven by
  scratch-home integration tests. In CI, config format checks, shipped
  plugin/doc-snippet checks, and stdio scope tests run; live host CLI
  `mcp list` probes are local-only and skip automatically when `claude`,
  `codex`, `copilot`, or `pancode` are not installed.
- Dependencies upgraded (click 8.5, pydantic 2.14, ruff 0.17, mypy 2.4).
- The MCP server moved from FastMCP to the `mcp` 2.x SDK. It serves the
  2026-07-28 protocol (stateless, `server/discover`) beside the `initialize`
  handshake of 2024-11-05 through 2025-11-25, publishes tool listings as
  cacheable, and declares an icon, a title and server instructions.
- Tool failures are `isError` results with a hint; results no longer carry a
  `status` field. Every input is bounded in its schema (persona names, message
  count and size, proposal ids, dimensions as enums, formats), every output
  has a schema, and long text fields are capped at 64 KiB with a `truncated`
  flag.
- `list_personas` pages with `cursor` and `limit`.
- `observe_interaction` is marked destructive: a silent auto-accept rewrites
  the user profile, git-commits it and re-renders `rendered/<persona>.md`.
- `import_profile` reads only regular files of at most 256 KiB inside the
  import root (`HELIOS_IMPORT_ROOT`, else the launch directory), refuses
  traversal and symlink escapes, and returns relative paths.
- `negotiate_update` without a `decision` asks the user through form
  elicitation when the client supports it (`input_required` on 2026-07-28,
  `elicitation/create` before). The request state is sealed, bound to the
  call's arguments, expires after five minutes and is single-use. Declining
  or cancelling changes nothing.
- The `helios` and `helios-observer` skills are served over MCP as
  `skill://` resources and through the `io.modelcontextprotocol/skills`
  extension. `src/helios_mcp/skills/` is their one source; the plugin and
  standalone copies are checked against it.
- File locks and git calls give up after 30 seconds instead of hanging.
- `.mcp.json` declares `"type": "stdio"`, sets `HELIOS_AGENT=claude-code` and
  passes `HELIOS_DIR` through; an empty `HELIOS_DIR` means the default
  `~/.helios`.
- Added `server.json` for the MCP registry.

## 0.5.0

- Renamed Helios to PanMind under PanStudio, Apache-2.0.
