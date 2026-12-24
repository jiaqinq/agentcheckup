# Auditing MCP server configuration

**Short answer:** most MCP risks are visible in the config file, not at runtime.
`agentcheckup` reads the configs your clients already have, applies 38 rules, and
tells you which settings are worth changing.

```bash
# Configuration only — starts nothing
agentcheckup audit --no-spawn
```

## Which clients it finds

26 locations on a normal machine, across 12 client families:

| Client | Where it looks |
|---|---|
| Claude Desktop | `%APPDATA%/Claude/claude_desktop_config.json` (Windows), `~/Library/Application Support/Claude/` (macOS), `~/.config/Claude/` (Linux) |
| Claude Code | `~/.claude.json`, plus per-project `projects[*].mcpServers` |
| Codex CLI | `~/.codex/config.toml` |
| Cursor | `~/.cursor/mcp.json`, `%APPDATA%/Cursor/User/settings.json` |
| VS Code / VSCodium / Windsurf | `User/settings.json` with `mcp.servers` |
| Cline / Roo Code / Kilo Code | `User/globalStorage/<extension>/settings/cline_mcp_settings.json` |
| Zed | `%APPDATA%/Zed/settings.json`, `~/.config/zed/settings.json` |
| Continue | `~/.continue/config.json` |
| Project-local | `.mcp.json`, `.cursor/mcp.json`, `.vscode/mcp.json` |

Four JSON shapes are handled, because clients disagree about nesting:

```jsonc
{"mcpServers": {...}}                    // Claude Desktop, Cursor, Claude Code
{"servers": {...}}                       // VS Code, some forks
{"mcp": {"servers": {...}}}              // VS Code settings.json
{"projects": {"/path": {"mcpServers": {...}}}}   // Claude Code, per project
```

Codex uses TOML, not JSON. On Python 3.10 `tomllib` does not exist, so that config
cannot be parsed — and the failure is **announced** (stderr plus a structured
`tomllib_unavailable` diagnostic) rather than swallowed. A silent skip makes a
Codex user believe they have no servers configured.

### Config files that could not be read

Every requested config gets a diagnostic, and a corrupt file is never confused
with a valid empty one:

| status | meaning | counts as loaded |
|---|---|:--:|
| `ok` | parsed, declares servers | yes |
| `empty` | valid file, no MCP servers | yes |
| `not_found` | explicit `--config` path does not exist | no |
| `permission_denied` | no read permission | no |
| `encoding_error` | not valid UTF-8 | no |
| `invalid_json` / `invalid_toml` | syntax error | no |
| `invalid_root` | top level is not an object/table | no |
| `invalid_server_block` | an MCP server block is not an object (e.g. `"mcpServers": []`, `"oops"` or `null`) | no |
| `invalid_server_entry` | a server declaration is not an object (e.g. `"bad": "oops"`) | no |
| `invalid_field_type` | a supported field has the wrong type (e.g. `command: []`, `url: {}`) | no |
| `tomllib_unavailable` | Python 3.10, no TOML parser | no |
| `read_error` | other OS-level read failure | no |

Structural validation covers the shapes this project actually reads:
`mcpServers`, `servers`, `mcp_servers`, `context_servers`, `mcp.servers`,
`mcp.mcpServers`, the matching `projects.<cwd>.mcpServers` entry, and Codex TOML
(`mcp_servers` / `mcpServers`). Fields checked: `command`, `url`, `serverUrl`,
`args`, `env`, `headers`, `env_vars`, `cwd`, `transport`, `type` and
`startup_timeout_sec`. Scalar `env`/`headers` values stay accepted (converted to
strings); lists/objects are rejected. Unknown extra keys inside a server entry and
unrelated top-level keys in generic settings files are ignored, and non-matching
project entries are not validated. When a file mixes valid and invalid
declarations, the valid servers are still audited while the file is marked failed
(`ok: false`, `configs_failed += 1`) and the invalid declarations never reach
launch identity, scope ordering, instance assignment or process start. The
diagnostic `detail` (and structured `issues` list) names the block/server/field and
the expected vs actual type — never the raw value.

Reports carry `configs_requested`, `configs_loaded`, `configs_failed` and
`config_diagnostics` (text, JSON and SARIF). Server coverage keeps its old meaning
— it only counts servers from configs that were readable — so a good config plus a
corrupt one shows `coverage: 1/1 (100%)` **and** `configs: 1/2 loaded (1 failed)`
with a provisional grade. Diagnostic messages never quote file contents,
credentials, env values or authorization headers. Candidate paths that
auto-discovery never found are not reported as broken; a discovered file that then
fails to read is.

`--require-complete` treats a config read failure as incomplete and exits 1 even
with `--fail-on never`. In normal mode a config failure exits non-zero unless you
explicitly pass `--fail-on never`. Diagnostics are per-audit: nothing is stored in
module-level state, so consecutive audits in one process cannot cross-contaminate.

```bash
# Narrow to the clients you care about
agentcheckup audit --client cursor --client codex
```

## The config rules

Seven rules read the config file itself:

| Rule | Severity | What it catches |
|---|---|---|
| `AGT101` | warning | `npx` package without a pinned version |
| `AGT102` | warning | `uvx` package without a pinned version |
| `AGT103` | warning | Config wraps the server in a shell |
| `AGT104` | error | Filesystem server rooted at a volume root |
| `AGT106` | error | Permission-bypass flag (`--yolo`, `--dangerously-skip-permissions`) |
| `AGT107` | warning | Credential stored in plaintext in the config |
| `AGT108` | warning | Remote server over plain `http://` |

The 37-rule total also counts 24 tool-definition rules and 6 suite rules. `AGT105`
("server did not return a tool list") is one of the suite rules, but it only shows
up during an audit — it is how a server that never answered gets recorded.

### Why `AGT104` is an error and `AGT101` is only a warning

An unpinned `npx` package means the next install may run different code. Annoying,
but the server still works and you can pin it later.

A filesystem server rooted at `/` or a drive root means one prompt injection
reaches SSH keys, browser profiles and every other project on the machine. That is
not a style issue, so it is not a warning.

### Why `AGT105` is info, not an error

A server that will not start is *unverified*, not *broken*. It might need a
credential you have not exported yet, or be a remote endpoint that refused the
HTTP handshake. Reporting it as an error trains people to ignore errors.

The report says how many servers were actually inspected:

```
coverage: 2/3 server(s) inspected (67%), 1 unverified
```

**A server that never answered is not a clean server**, and the two must not look
alike.

## What "auditing" does not mean here

- **No CVE scanning.** This is not a vulnerability scanner. It reads your config
  and your tool definitions; it does not compare package versions against advisory
  databases.
- **No runtime protection.** It does not sit between your agent and the servers.
- **No credential validation.** It detects a token written in plaintext; it does
  not tell you whether the token is valid or over-scoped.

If you need those, they are different tools with different threat models.

## A note on what gets executed

`audit` starts the servers in your config, because `tools/list` is the only way to
see the tool manifest. That is a real decision with real consequences: a server
process can do whatever it was written to do.

```bash
agentcheckup audit --dry-run   # print the commands, run nothing
agentcheckup audit --no-spawn  # audit the config only
agentcheckup audit --probe     # explicit "yes, start them"
```

## See also

- [Conflict detection](mcp-tool-conflict-detection.md)
- [Token cost of the tool manifest](mcp-tool-manifest-token-cost.md)
- [Rule reference](rules.md) · [Repository](https://github.com/jiaqinq/agentcheckup)
