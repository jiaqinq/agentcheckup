"""Find MCP client configs without asking the user where they are.

Every client invented its own filename, its own nesting and its own idea of where
"user config" lives. The point of ``agentcheckup`` is that you type one word and it
finds them, so this module is the difference between "a linter" and "a doctor".

Coverage is the whole product here. A client we cannot find is a client we cannot
diagnose, so the path table below is deliberately explicit rather than clever.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from .models import ServerConfig

HOME = Path.home()


class ConfigLocation(NamedTuple):
    """One place a client keeps its server list.

    ``client`` and ``scope`` are separate on purpose. Claude Code's project
    ``.mcp.json`` is still Claude Code — it is the same client at a different
    scope, and a name clash between the two scopes is a shadowing rule, not two
    clients that never meet.
    """

    label: str
    path: Path
    client: str
    scope: str  # "user" | "project" | "local"

#: Keys that hold a server map at the top level of a config file.
SERVER_BLOCKS = ("mcpServers", "servers", "mcp_servers", "context_servers")

#: VS Code extension ids that store MCP servers in globalStorage.
VSCODE_EXTENSIONS = (
    ("Cline", "saoudrizwan.claude-dev"),
    ("Roo Code", "rooveterinaryinc.roo-cline"),
    ("Kilo Code", "kilocode.kilo-code"),
)


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))


def _platform_app_dir() -> Path:
    """Where GUI apps keep per-user data on this OS."""
    if sys.platform == "win32":
        return _appdata()
    if sys.platform == "darwin":
        return HOME / "Library" / "Application Support"
    return HOME / ".config"


def _editor_bases() -> list[tuple[str, Path]]:
    """VS Code and its forks, which share the globalStorage layout."""
    root = _platform_app_dir()
    return [
        ("VS Code", root / "Code"),
        ("Cursor", root / "Cursor"),
        ("VSCodium", root / "VSCodium"),
        ("Windsurf", root / "Windsurf"),
    ]


def candidate_paths(cwd: Path | None = None) -> list[ConfigLocation]:
    """Every known config location, with a human label. May not exist."""
    cwd = cwd or Path.cwd()
    app = _platform_app_dir()
    out: list[ConfigLocation] = []

    # Desktop clients
    out.append(ConfigLocation("Claude Desktop", app / "Claude" / "claude_desktop_config.json", "Claude Desktop", "user"))
    out.append(ConfigLocation("Zed", app / "Zed" / "settings.json", "Zed", "user"))

    # Editors: per-extension globalStorage
    for editor, base in _editor_bases():
        for label, extension in VSCODE_EXTENSIONS:
            out.append(
                ConfigLocation(
                    f"{label} ({editor})",
                    base / "User" / "globalStorage" / extension / "settings" / "cline_mcp_settings.json",
                    f"{label} ({editor})",
                    "user",
                )
            )
        # VS Code 1.102+ keeps MCP servers under `mcp.servers` in settings.json.
        out.append(
            ConfigLocation(
                f"{editor} settings", base / "User" / "settings.json", f"{editor} settings", "user"
            )
        )

    # Cross-platform, user-level
    out += [
        ConfigLocation("Claude Code", HOME / ".claude.json", "Claude Code", "user"),
        ConfigLocation("Cursor", HOME / ".cursor" / "mcp.json", "Cursor", "user"),
        ConfigLocation("Zed (config dir)", HOME / ".config" / "zed" / "settings.json", "Zed (config dir)", "user"),
        ConfigLocation("Codex CLI", HOME / ".codex" / "config.toml", "Codex CLI", "user"),
        ConfigLocation("Continue", HOME / ".continue" / "config.json", "Continue", "user"),
    ]

    # Project-local. These belong to the client named in the third field, not to
    # a client of their own: `.cursor/mcp.json` is Cursor at project scope.
    out += [
        ConfigLocation("project .mcp.json", cwd / ".mcp.json", "Claude Code", "project"),
        ConfigLocation("project Cursor", cwd / ".cursor" / "mcp.json", "Cursor", "project"),
        ConfigLocation("project VS Code", cwd / ".vscode" / "mcp.json", "VS Code", "project"),
    ]

    return out


def discover(cwd: Path | None = None) -> list[ConfigLocation]:
    """Return only the configs that actually exist, deduplicated."""
    found: list[ConfigLocation] = []
    seen: set[str] = set()
    for location in candidate_paths(cwd):
        path = location.path
        try:
            key = str(path.resolve()).lower()
        except OSError:
            key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if path.is_file():
                found.append(location)
        except OSError:
            continue
    return found



@dataclass(frozen=True)
class ConfigIssue:
    """One structural problem inside an otherwise-readable config file.

    Never stores raw field values: only where the problem is and the expected /
    actual *types*, so diagnostics can be pasted into an issue without leaking
    credentials or config contents.
    """

    kind: str
    location: str
    server: str | None = None
    field: str | None = None
    expected: str = ""
    actual: str = ""

    def describe(self) -> str:
        if self.kind == "invalid_server_block":
            return f"block '{self.location}': expected {self.expected}, got {self.actual}"
        if self.kind == "invalid_server_entry":
            return (
                f"server '{self.server}' in block '{self.location}': "
                f"expected {self.expected}, got {self.actual}"
            )
        where = f"field '{self.field}'" if self.field else "value"
        prefix = f"server '{self.server}' " if self.server else ""
        return f"{prefix}{where}: expected {self.expected}, got {self.actual}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "location": self.location,
            "server": self.server,
            "field": self.field,
            "expected": self.expected,
            "actual": self.actual,
        }


#: Higher rank wins when one file has several kinds of structural issue.
_ISSUE_RANK = {
    "invalid_server_block": 3,
    "invalid_server_entry": 2,
    "invalid_field_type": 1,
}

#: Scalar JSON/TOML values accepted for env/headers values (converted to str).
_SCALAR_TYPES = (str, int, float, bool)


def _validate_scalar_mapping(
    value: object, field: str, server: str, location: str, issues: list[ConfigIssue]
) -> None:
    if not isinstance(value, dict):
        issues.append(
            ConfigIssue(
                "invalid_field_type", location, server=server, field=field,
                expected="object of scalar values", actual=type(value).__name__,
            )
        )
        return
    for item in value.values():
        if not isinstance(item, _SCALAR_TYPES):
            issues.append(
                ConfigIssue(
                    "invalid_field_type", location, server=server, field=field,
                    expected="object of scalar values", actual=type(item).__name__,
                )
            )
            return


def _validate_string_list(
    value: object, field: str, server: str, location: str, issues: list[ConfigIssue]
) -> None:
    if not isinstance(value, list):
        issues.append(
            ConfigIssue(
                "invalid_field_type", location, server=server, field=field,
                expected="array of strings", actual=type(value).__name__,
            )
        )
        return
    for item in value:
        if not isinstance(item, str):
            issues.append(
                ConfigIssue(
                    "invalid_field_type", location, server=server, field=field,
                    expected="array of strings", actual=f"array containing {type(item).__name__}",
                )
            )
            return


def _validate_server_fields(
    entry: dict, server: str, location: str, issues: list[ConfigIssue]
) -> None:
    """Validate the fields this project actually reads from a server entry.

    Unknown extra keys (``disabled``, ``autoApprove`` …) are ignored so configs
    from clients with extra options are not rejected. ``None`` for an optional
    field is treated as absent, matching the pre-existing reader.
    """
    for field in ("command", "url", "serverUrl", "cwd", "transport", "type"):
        if field in entry and entry[field] is not None and not isinstance(entry[field], str):
            issues.append(
                ConfigIssue(
                    "invalid_field_type", location, server=server, field=field,
                    expected="string", actual=type(entry[field]).__name__,
                )
            )
    if "args" in entry and entry["args"] is not None:
        _validate_string_list(entry["args"], "args", server, location, issues)
    for field in ("env", "headers"):
        if field in entry and entry[field] is not None:
            _validate_scalar_mapping(entry[field], field, server, location, issues)
    if "env_vars" in entry and entry["env_vars"] is not None:
        _validate_string_list(entry["env_vars"], "env_vars", server, location, issues)
    if "startup_timeout_sec" in entry and entry["startup_timeout_sec"] is not None:
        startup = entry["startup_timeout_sec"]
        if isinstance(startup, bool) or not isinstance(startup, (int, float)):
            issues.append(
                ConfigIssue(
                    "invalid_field_type", location, server=server, field="startup_timeout_sec",
                    expected="number", actual=type(startup).__name__,
                )
            )


def _servers_from_validated_block(
    block: object,
    location: str,
    source: str,
    client: str,
    scope: str,
    issues: list[ConfigIssue],
) -> list[ServerConfig]:
    if not isinstance(block, dict):
        issues.append(
            ConfigIssue(
                "invalid_server_block", location,
                expected="object", actual=type(block).__name__,
            )
        )
        return []
    servers: list[ServerConfig] = []
    for name, entry in block.items():
        if not isinstance(entry, dict):
            issues.append(
                ConfigIssue(
                    "invalid_server_entry", location, server=str(name),
                    expected="object", actual=type(entry).__name__,
                )
            )
            continue
        local: list[ConfigIssue] = []
        _validate_server_fields(entry, str(name), location, local)
        if local:
            issues.extend(local)
            continue
        servers.append(
            ServerConfig.from_raw(name, entry, source=source, client=client, scope=scope)
        )
    return servers


def _same_path(a: str | Path, b: str | Path) -> bool:
    """Compare two paths the way the filesystem would."""
    try:
        left = Path(str(a)).expanduser().resolve()
        right = Path(str(b)).expanduser().resolve()
    except (OSError, ValueError):
        return str(a) == str(b)
    if sys.platform == "win32":
        return str(left).lower() == str(right).lower()
    return left == right


def _extract_servers(
    payload: dict, tag: str, client: str = "", scope: str = "", cwd: Path | None = None
) -> tuple[list[ServerConfig], list[ConfigIssue]]:
    """Pull every server map out of one config document, diagnosing bad shapes.

    Three shapes exist in the wild and all three are load-bearing:

    - top level: ``{"mcpServers": {...}}`` - Claude Desktop, Claude Code, Cursor
    - nested under ``mcp``: ``{"mcp": {"servers": {...}}}`` - VS Code settings.json
    - per project: ``{"projects": {"/path": {"mcpServers": {...}}}}`` - Claude Code

    The per-project shape is **local scope**: those servers load only when Claude
    Code runs in that directory. Only the entry matching ``cwd`` is read and
    validated; other projects (and unrelated top-level keys in generic settings
    files) are ignored rather than reported.

    Valid declarations survive next to invalid ones; every malformed block,
    entry or field is returned as a :class:`ConfigIssue` instead of being
    silently dropped or crashing later in launch-identity hashing.
    """
    servers: list[ServerConfig] = []
    issues: list[ConfigIssue] = []

    for key in SERVER_BLOCKS:
        if key in payload:
            servers.extend(
                _servers_from_validated_block(
                    payload[key], key, tag, client, scope, issues
                )
            )

    mcp = payload.get("mcp")
    if isinstance(mcp, dict):
        for key in ("servers", "mcpServers"):
            if key in mcp:
                servers.extend(
                    _servers_from_validated_block(
                        mcp[key], f"mcp.{key}", f"{tag} [mcp]", client, scope, issues
                    )
                )

    projects = payload.get("projects")
    if isinstance(projects, dict):
        here = cwd or Path.cwd()
        for project_path, project in projects.items():
            if not isinstance(project, dict):
                continue
            if not _same_path(project_path, here):
                continue
            if "mcpServers" in project:
                servers.extend(
                    _servers_from_validated_block(
                        project["mcpServers"],
                        "projects.<current>.mcpServers",
                        f"{tag} :: {project_path}",
                        client,
                        "local",
                        issues,
                    )
                )

    return servers, issues


def _servers_from_payload(
    payload: dict, tag: str, client: str = "", scope: str = "", cwd: Path | None = None
) -> list[ServerConfig]:
    """Backward-compatible helper: valid servers only, invalid ones skipped."""
    return _extract_servers(payload, tag, client, scope, cwd)[0]


@dataclass(frozen=True)
class ConfigDiagnostic:
    """Structured outcome of reading one config file.

    ``status`` is one of: ``ok``, ``empty``, ``not_found``, ``permission_denied``,
    ``encoding_error``, ``invalid_json``, ``invalid_toml``, ``invalid_root``,
    ``invalid_server_block``, ``invalid_server_entry``, ``invalid_field_type``,
    ``tomllib_unavailable`` or ``read_error``. Only ``ok`` and ``empty`` are
    successful loads (``ok`` has servers, ``empty`` is a valid document with zero
    servers). ``detail`` and ``issues`` are written from fixed templates, names,
    field names and type names — never from raw field values, file contents or
    secret values.
    """

    path: str
    label: str
    status: str
    server_count: int = 0
    detail: str = ""
    issues: tuple[dict[str, Any], ...] = ()

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "empty")

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "label": self.label,
            "status": self.status,
            "ok": self.ok,
            "server_count": self.server_count,
            "detail": self.detail,
            "issues": [dict(issue) for issue in self.issues],
        }


@dataclass
class ConfigLoadResult:
    servers: list[ServerConfig]
    diagnostic: ConfigDiagnostic


def _summarize_issues(issues: list[ConfigIssue]) -> tuple[str, str]:
    primary = max(issues, key=lambda issue: _ISSUE_RANK[issue.kind])
    detail = primary.describe()
    if len(issues) > 1:
        detail += f" (+{len(issues) - 1} more issue(s))"
    return primary.kind, detail


def _servers_from_toml_payload(
    payload: dict, tag: str, client: str, scope: str
) -> list[ServerConfig]:
    """Backward-compatible helper: valid servers only, invalid ones skipped."""
    return _extract_servers_toml(payload, tag, client, scope)[0]


def _extract_servers_toml(
    payload: dict, tag: str, client: str, scope: str
) -> tuple[list[ServerConfig], list[ConfigIssue]]:
    servers: list[ServerConfig] = []
    issues: list[ConfigIssue] = []
    for key in ("mcp_servers", "mcpServers"):
        if key in payload:
            servers.extend(
                _servers_from_validated_block(
                    payload[key], key, tag, client, scope, issues
                )
            )
    return servers, issues


def load_config(
    path: Path,
    label: str = "",
    *,
    client: str | None = None,
    scope: str = "",
    cwd: Path | None = None,
) -> ConfigLoadResult:
    """Read one config file and return servers plus a structured diagnostic.

    Pure per-call state: never touches module-level skip lists, so repeated or
    interleaved audits cannot leak diagnostics into each other. Error details
    never include file contents, credentials or header values.
    """
    path = Path(path)
    label = label or path.name
    client = label if client is None else client

    def _fail(status: str, detail: str) -> ConfigLoadResult:
        return ConfigLoadResult(
            [], ConfigDiagnostic(str(path), label, status, 0, detail)
        )

    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return _fail("not_found", "file does not exist")
    except NotADirectoryError:
        return _fail("not_found", "path is not inside an existing directory")
    except PermissionError:
        return _fail("permission_denied", "permission denied reading config file")
    except IsADirectoryError:
        return _fail("read_error", "path is a directory, not a config file")
    except OSError as exc:
        return _fail("read_error", f"OS error {exc.errno} while reading config file")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return _fail("encoding_error", f"config is not valid UTF-8 at byte offset {exc.start}")

    tag = f"{label} ({path})"
    is_toml = path.suffix.lower() == ".toml"

    if is_toml:
        try:
            import tomllib
        except ImportError:
            return _fail("tomllib_unavailable", "TOML parsing needs Python 3.11+ (tomllib)")
        try:
            payload = tomllib.loads(text)
        except ValueError:
            # tomllib.TOMLDecodeError subclasses ValueError. Do not echo the
            # parser message in case a parser version quotes source lines.
            return _fail("invalid_toml", "config is not valid TOML syntax")
        if not isinstance(payload, dict):
            return _fail("invalid_root", "expected a TOML table at top level")
        servers, issues = _extract_servers_toml(payload, tag, client, scope)
    else:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            return _fail(
                "invalid_json", f"config is not valid JSON (line {exc.lineno}, column {exc.colno})"
            )
        except RecursionError:
            return _fail("invalid_json", "JSON nesting is too deep to parse")
        if not isinstance(payload, dict):
            return _fail(
                "invalid_root",
                f"expected a JSON object at top level, got {type(payload).__name__}",
            )
        servers, issues = _extract_servers(payload, tag, client, scope, cwd)

    if issues:
        status, detail = _summarize_issues(issues)
        return ConfigLoadResult(
            servers,
            ConfigDiagnostic(
                str(path),
                label,
                status,
                len(servers),
                detail,
                tuple(issue.as_dict() for issue in issues[:100]),
            ),
        )

    status = "ok" if servers else "empty"
    detail = f"{len(servers)} server(s) declared" if servers else "valid config with no MCP servers"
    return ConfigLoadResult(
        servers, ConfigDiagnostic(str(path), label, status, len(servers), detail)
    )


def _load_json(
    path: Path, label: str, client: str = "", scope: str = "", cwd: Path | None = None
) -> list[ServerConfig]:
    return load_config(path, label, client=client, scope=scope, cwd=cwd).servers


#: Legacy TOML skip log kept only for callers of the old load_servers/_load_toml
#: wrappers. ``audit`` uses load_config() diagnostics directly and never reads or
#: writes this list, so consecutive audits cannot cross-contaminate.
TOML_SKIPPED: list[str] = []


def take_toml_skips() -> list[str]:
    """Drain the legacy skip log so a caller can report it once."""
    taken = list(TOML_SKIPPED)
    TOML_SKIPPED.clear()
    return taken


def _load_toml(
    path: Path, label: str, client: str = "", scope: str = ""
) -> list[ServerConfig]:
    result = load_config(path, label, client=client, scope=scope)
    if not result.diagnostic.ok:
        if result.diagnostic.status == "tomllib_unavailable":
            TOML_SKIPPED.append(f"{path} (needs Python 3.11+ for tomllib)")
        else:
            TOML_SKIPPED.append(f"{path} ({result.diagnostic.detail})")
    return result.servers


#: Documented scope precedence per client, highest first.
#:
#: Only clients whose documentation states the rule appear here. Cursor and VS
#: Code both read a user file and a workspace file but document no rule for a
#: duplicate name, so they are deliberately absent: guessing would either hide a
#: real collision or invent one. The caller reports the ambiguity instead.
#:
#: Claude Code: "When the same server is defined in more than one place, Claude
#: Code connects to it once, using the definition from the highest-precedence
#: source. The entire server entry from that source is used; fields are not
#: merged across scopes." Order: Local > Project > User.
SCOPE_PRECEDENCE: dict[str, tuple[str, ...]] = {
    "Claude Code": ("local", "project", "user"),
}


def resolve_scopes(
    servers: list[ServerConfig],
) -> tuple[list[ServerConfig], list[tuple[ServerConfig, ServerConfig]]]:
    """Drop servers shadowed by a higher-precedence scope of the same client.

    Returns ``(kept, shadowed)`` where ``shadowed`` pairs each dropped server with
    the one that wins. Two entries at the *same* scope are not shadowing — that
    is a genuine duplicate and stays in the list, so it can still be reported.
    """
    groups: dict[tuple[str, str], list[ServerConfig]] = {}
    for server in servers:
        groups.setdefault((server.client, server.name), []).append(server)

    dropped: set[int] = set()
    shadowed: list[tuple[ServerConfig, ServerConfig]] = []

    for (client, _name), group in groups.items():
        order = SCOPE_PRECEDENCE.get(client)
        if not order or len(group) < 2:
            continue
        ranked = [server for server in group if server.scope in order]
        if len(ranked) < 2:
            continue
        ranked.sort(
            key=lambda server: (
                order.index(server.scope),
                server.launch_identity,
                server.client,
                server.scope,
            )
        )
        winner = ranked[0]
        winner_rank = order.index(winner.scope)
        for loser in ranked[1:]:
            if order.index(loser.scope) > winner_rank:
                dropped.add(id(loser))
                shadowed.append((loser, winner))

    kept = [server for server in servers if id(server) not in dropped]
    shadowed.sort(
        key=lambda pair: (
            pair[0].client,
            pair[0].name,
            pair[0].scope,
            pair[0].launch_identity,
        )
    )
    return kept, shadowed


def load_servers(
    path: Path,
    label: str = "",
    *,
    client: str | None = None,
    scope: str = "",
    cwd: Path | None = None,
) -> list[ServerConfig]:
    """Read servers from one config, whatever format it is in.

    ``client`` and ``scope`` are passed in by discovery, which knows both. A
    caller that only has a path gets ``client=label`` and an empty scope, which
    is the pre-scope behaviour: no precedence is assumed for it.
    """
    label = label or path.name
    client = label if client is None else client
    if path.suffix.lower() == ".toml":
        return _load_toml(path, label, client, scope)
    result = load_config(path, label, client=client, scope=scope, cwd=cwd)
    return result.servers

