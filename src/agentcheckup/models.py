"""Core data model for agentcheckup.

Everything here is deliberately dependency-free so the package keeps working
across MCP spec revisions without chasing an SDK release.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"error": 3, "warning": 2, "info": 1}[self.value]


@dataclass(frozen=True)
class Finding:
    """A single lint result.

    ``rule`` is a stable id (AGT0xx) so CI configs and suppressions never break
    when wording changes.
    """

    rule: str
    severity: Severity
    message: str
    tool: str | None = None
    hint: str | None = None
    where: str | None = None

    @property
    def fingerprint(self) -> str:
        """Stable identity for baselines.

        Built from rule, tool, where and message. Severity is excluded on
        purpose: escalating a rule must not orphan every baseline entry, and the
        point of a baseline is "this existed before", not "this looked the same".
        """
        material = "|".join(
            [self.rule, self.tool or "", self.where or "", self.message]
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "rule": self.rule,
            "severity": self.severity.value,
            "message": self.message,
        }
        if self.tool:
            out["tool"] = self.tool
        if self.hint:
            out["hint"] = self.hint
        if self.where:
            out["where"] = self.where
        return out


@dataclass
class Tool:
    """One entry from ``tools/list``."""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    annotations: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_raw(cls, data: dict[str, Any]) -> Tool:
        schema = data.get("inputSchema") or data.get("input_schema") or {}
        if not isinstance(schema, dict):
            schema = {}
        annotations = data.get("annotations") or {}
        if not isinstance(annotations, dict):
            annotations = {}
        description = data.get("description") or ""
        if not isinstance(description, str):
            description = str(description)
        return cls(
            name=str(data.get("name", "")),
            description=description,
            input_schema=schema,
            annotations=annotations,
            raw=data,
        )

    def properties(self) -> dict[str, Any]:
        props = self.input_schema.get("properties")
        return props if isinstance(props, dict) else {}

    def required(self) -> list[str]:
        req = self.input_schema.get("required")
        if not isinstance(req, list):
            return []
        return [str(x) for x in req]


@dataclass
class ServerConfig:
    """A server entry lifted from an MCP client config file."""

    name: str
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    #: The transport named in the config: ``http`` / ``streamable-http`` for the
    #: current transport, ``sse`` for the deprecated HTTP+SSE one. Empty when the
    #: config does not say, in which case Streamable HTTP is attempted.
    transport: str = ""
    source: str | None = None
    #: Unique key for this *instance*. Two configs can both declare a server
    #: called `filesystem`; they are different instances and must not share a
    #: slot in `tools_by_server`, or one silently overwrites the other.
    instance: str | None = None
    #: Which client this server was declared in (Cursor, Codex CLI, ...). Two
    #: clients never load each other's config, so a name clash between them is
    #: not a runtime collision.
    client: str = ""
    #: Where within that client: ``user``, ``project``, ``local`` or ``explicit``.
    #: Scope is not the same thing as client — Claude Code's project ``.mcp.json``
    #: is still Claude Code, and it shadows the user-level entry of the same name
    #: rather than colliding with it.
    scope: str = ""
    #: Codex's ``env_vars``: names to inherit from the parent environment. The
    #: values are never stored or printed here — only the names, which are not
    #: secrets by themselves.
    env_passthrough: list[str] = field(default_factory=list)
    #: Extra HTTP headers for a remote (``url``) server, e.g. an ``Authorization``
    #: bearer token. Names are safe to show; values are treated as secrets and
    #: are never printed — only echoed back to the server they belong to.
    headers: dict[str, str] = field(default_factory=dict)
    #: Codex's ``startup_timeout_sec``. Used as this server's deadline when the
    #: caller did not pass an explicit --timeout.
    startup_timeout: float | None = None
    #: Optional working directory for a stdio server (affects what it launches).
    cwd: str | None = None
    #: All known client labels that own this physical server after merging
    #: identical launch specs (e.g. ``{"Codex CLI", "Cursor"}``). Empty when only
    #: ``client`` is set or when ownership is unknown.
    clients: frozenset[str] = frozenset()

    @property
    def key(self) -> str:
        return self.instance or self.name

    @property
    def client_set(self) -> frozenset[str]:
        """Known clients this server belongs to; empty means unknown ownership."""
        if self.clients:
            return frozenset(self.clients)
        return frozenset({self.client}) if self.client else frozenset()

    @property
    def launch_identity(self) -> tuple:
        """Exact, case-sensitive physical launch/connection identity.

        Compared in-process only (never rendered). ``args`` and ``url`` are NOT
        lowercased: URL paths, query values and command arguments are
        case-sensitive on many servers and filesystems.
        """
        return (
            self.command or "",
            tuple(self.args),
            self.url or "",
            tuple(sorted(self.env.items())),
            tuple(sorted(self.headers.items())),
            self.transport,
            self.cwd or "",
            tuple(sorted(self.env_passthrough)),
        )

    @classmethod
    def from_raw(
        cls,
        name: str,
        data: dict[str, Any],
        source: str | None = None,
        client: str = "",
        scope: str = "",
    ) -> ServerConfig:
        args_raw = data.get("args")
        # Only well-typed values are kept here; structure validation in
        # discovery.load_config diagnoses malformed configs before this point,
        # and direct callers get safe empty defaults instead of crashing later
        # in launch-identity hashing.
        args = (
            [a for a in args_raw if isinstance(a, str)]
            if isinstance(args_raw, list)
            else []
        )
        env_raw = data.get("env")
        env = (
            {
                str(k): str(v)
                for k, v in env_raw.items()
                if isinstance(v, (str, int, float, bool))
            }
            if isinstance(env_raw, dict)
            else {}
        )
        env_vars_raw = data.get("env_vars")
        env_vars = (
            [name for name in env_vars_raw if isinstance(name, str) and name.strip()]
            if isinstance(env_vars_raw, list)
            else []
        )
        raw_headers = data.get("headers")
        headers = (
            {
                str(k): str(v)
                for k, v in raw_headers.items()
                if isinstance(v, (str, int, float, bool))
            }
            if isinstance(raw_headers, dict)
            else {}
        )
        raw_type = data.get("type")
        raw_transport = data.get("transport")
        transport = (
            (raw_type if isinstance(raw_type, str) and raw_type else "")
            or (raw_transport if isinstance(raw_transport, str) else "")
        ).strip().lower()
        startup = data.get("startup_timeout_sec")
        if isinstance(startup, bool) or not isinstance(startup, (int, float)) or startup <= 0:
            startup = None
        raw_cwd = data.get("cwd")
        cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else None
        raw_command = data.get("command")
        command = raw_command if isinstance(raw_command, str) else None
        raw_url = data.get("url")
        raw_server_url = data.get("serverUrl")
        url = (
            raw_url if isinstance(raw_url, str) and raw_url
            else raw_server_url if isinstance(raw_server_url, str) and raw_server_url
            else None
        )
        return cls(
            name=name,
            command=command,
            args=args,
            env=env,
            url=url,
            transport=transport,
            source=source,
            client=client,
            scope=scope,
            env_passthrough=env_vars,
            headers=headers,
            startup_timeout=float(startup) if startup else None,
            cwd=cwd,
        )


def grade_for(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


#: Points charged against a manifest's budget.
#:
#: ``info`` is capped rather than free: a rule that fires on 18 of 18 tools in
#: the official MCP servers is expressing a preference, but a report full of
#: nudges should not still earn an A either.
SEVERITY_WEIGHT = {Severity.ERROR: 10, Severity.WARNING: 3, Severity.INFO: 1}

#: Info findings can cost at most this many points in total.
INFO_CAP = 10

#: Points of budget granted per tool.
BUDGET_PER_TOOL = 20


def score_findings(findings: list[Finding], tool_count: int = 1) -> int:
    """Score 0-100, normalised per tool so a big manifest is not punished for size.

    Calibrated against four real cases rather than invented: the three official
    MCP servers (18 tools, 12 warnings, 77 nudges) land at 87; a manifest with a
    hard collision, an unpinned package and a plaintext token lands at 79; the
    deliberately broken fixture lands at 35; a clean manifest at 100.

    A flat subtraction scored the official servers 0/100, which tells the reader
    nothing and makes the tool look broken.
    """
    penalty = sum(SEVERITY_WEIGHT[f.severity] for f in findings)
    infos = sum(1 for f in findings if f.severity is Severity.INFO)
    if infos:
        # Replace the per-finding info charge with the capped one.
        penalty += min(infos, INFO_CAP) - infos
    budget = BUDGET_PER_TOOL * max(tool_count, 1)
    return round(100 * max(0.0, 1 - penalty / budget))
