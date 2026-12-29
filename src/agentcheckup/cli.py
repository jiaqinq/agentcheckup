"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

from .discovery import (  # noqa: F401 - load_servers re-exported for compatibility
    ConfigLocation,
    discover,
    load_config,
    load_servers,
    resolve_scopes,
)
from .engine import Report, lint_audit, lint_servers, lint_tools
from .http import HttpSession, redact_url, sanitize_text, server_secret_values
from .loader import LoadError, StdioSession, load_from_file, servers_from_config
from .models import ServerConfig, Severity, Tool
from .report import __version__, render_json, render_rule_list, render_sarif, render_text

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2

THRESHOLDS = {
    "error": Severity.ERROR,
    "warning": Severity.WARNING,
    "info": Severity.INFO,
}


def _add_output_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=("text", "json", "sarif"), default="text")
    parser.add_argument(
        "--fail-on",
        choices=("error", "warning", "info", "never"),
        default="error",
        help="Exit non-zero at or above this severity (default: error).",
    )
    parser.add_argument("--min-score", type=int, default=None, help="Also fail below this score.")
    parser.add_argument("--verbose", action="store_true", help="Show extra detail per finding.")
    parser.add_argument(
        "--baseline",
        metavar="PATH",
        default=None,
        help=(
            "Withhold findings already recorded in this file and fail only on new "
            "ones. Write it with --write-baseline."
        ),
    )
    parser.add_argument(
        "--write-baseline",
        metavar="PATH",
        default=None,
        help="Record the current findings to PATH so a later run can ignore them.",
    )
    parser.add_argument(
        "--json-out",
        metavar="PATH",
        default=None,
        help="Also write the JSON report here, whatever --format says.",
    )
    parser.add_argument(
        "--sarif-out",
        metavar="PATH",
        default=None,
        help="Also write a SARIF report here. One run, three outputs.",
    )


def _non_negative_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a non-negative integer, got {value!r}") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"expected a non-negative integer, got {value!r}")
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentcheckup",
        description="Diagnose your agent setup: tool conflicts, risky config, context budget.",
    )
    parser.add_argument("--version", action="version", version=f"agentcheckup {__version__}")
    sub = parser.add_subparsers(dest="command")

    audit = sub.add_parser(
        "audit",
        help="Audit every MCP client config found on this machine (default command).",
    )
    audit.add_argument(
        "--config",
        action="append",
        default=[],
        metavar="PATH",
        help="Extra config file to include (repeatable).",
    )
    audit.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=(
            "Seconds to wait for each server's tools/list. Default: the server's "
            "own startup_timeout_sec if its config sets one, else 25."
        ),
    )
    audit.add_argument(
        "--no-spawn",
        action="store_true",
        help="Do not start servers; check configs only. Fast, but no conflict detection.",
    )
    audit.add_argument(
        "--no-discover",
        action="store_true",
        help="Do not auto-find configs; audit only the ones passed with --config.",
    )
    audit.add_argument(
        "--client",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "Only audit configs discovered for this client (repeatable, case-insensitive "
            "substring). e.g. --client cursor --client codex"
        ),
    )
    audit.add_argument(
        "--probe",
        action="store_true",
        help=(
            "Acknowledge that servers in your config will be probed: stdio servers "
            "are started, remote URLs are fetched. The audit does it either way and "
            "only says so; --no-spawn is the way to skip."
        ),
    )
    audit.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Print what would be probed (commands and URLs), then exit. Nothing is "
            "executed. Implies --no-spawn."
        ),
    )
    audit.add_argument(
        "--token-breakdown",
        action="store_true",
        help="Rank servers by estimated manifest tokens. Use --verbose to show all rows.",
    )
    audit.add_argument(
        "--max-manifest-tokens",
        type=_non_negative_int,
        metavar="N",
        help=(
            "Fail (exit 1) if the combined manifest estimate exceeds N or a config or "
            "tool list is incomplete. Requires probing, even with --fail-on never."
        ),
    )
    audit.add_argument(
        "--max-soft-pairs",
        dest="max_soft_pairs",
        type=_non_negative_int,
        default=60_000,
        metavar="N",
        help=(
            "Budget for soft (AGT203) similarity scorings. 0 disables soft "
            "scoring but keeps exact and normalised conflicts. Default: 60000."
        ),
    )
    audit.add_argument(
        "--require-complete",
        dest="require_complete",
        action="store_true",
        help=(
            "Fail (exit 1) if any server was unverified/partial or conflict "
            "analysis was partial or disabled. Incompatible with --no-spawn/--dry-run."
        ),
    )
    _add_output_flags(audit)

    scan = sub.add_parser(
        "scan", help="Lint one tools/list manifest (file, stdio command, or remote URL)."
    )
    scan.add_argument("path", nargs="?", help="JSON file containing a tools array.")
    scan.add_argument("--cmd", dest="cmd", help="Spawn this stdio server and lint its live tools/list.")
    scan.add_argument(
        "--url",
        dest="url",
        help="Introspect this remote MCP endpoint over Streamable HTTP and lint its tools.",
    )
    scan.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Seconds to wait for a live --cmd or --url server. Default: 30.",
    )
    _add_output_flags(scan)

    cfg = sub.add_parser("config", help="Audit a single client config file.")
    cfg.add_argument("path", help="e.g. claude_desktop_config.json or .vscode/mcp.json")
    _add_output_flags(cfg)

    sub.add_parser("rules", help="List every rule with its id and severity.")
    return parser


def _emit(report: Report, args: argparse.Namespace) -> None:
    # Side outputs first: CI reads them even when the human view is what printed.
    if args.json_out:
        Path(args.json_out).write_text(render_json(report), encoding="utf-8")
    if args.sarif_out:
        Path(args.sarif_out).write_text(render_sarif(report), encoding="utf-8")

    if args.format == "json":
        print(render_json(report))
    elif args.format == "sarif":
        print(render_sarif(report))
    else:
        print(render_text(report, verbose=args.verbose))


DEFAULT_TIMEOUT = 25.0


def _child_env(server: ServerConfig) -> dict[str, str] | None:
    """Resolve Codex's ``env_vars`` allowlist against the current environment.

    ``env_vars`` is a list of *names* to inherit; the values live in the parent
    process. They are read at spawn time, passed to the child, and never stored,
    logged or rendered — the report only ever shows names.
    """
    resolved: dict[str, str] = {}
    for name in server.env_passthrough:
        value = os.environ.get(name)
        if value is not None:
            resolved[name] = value
    resolved.update(server.env)  # an explicit env entry wins over passthrough
    return resolved or None


def _server_timeout(args: argparse.Namespace, server: ServerConfig) -> float:
    """--timeout if given, else the server's own startup_timeout_sec, else 25."""
    if args.timeout is not None:
        return args.timeout
    return server.startup_timeout or DEFAULT_TIMEOUT


def _apply_baseline(report: Report, args: argparse.Namespace) -> Report | None:
    """Write and/or apply a baseline. Returns None when the file is unusable.

    A baseline is how an existing project adopts the tool at all: the first run
    on a real repo finds things that predate you, and failing CI on all of them
    means nobody turns it on.
    """
    write_path = getattr(args, "write_baseline", None)
    if write_path:
        payload = {
            "version": 1,
            "findings": [
                {
                    "fingerprint": finding.fingerprint,
                    "rule": finding.rule,
                    "severity": finding.severity.value,
                    "tool": finding.tool,
                    "message": finding.message,
                }
                for finding in report.findings
            ],
        }
        try:
            Path(write_path).write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            print(f"agentcheckup: cannot write baseline {write_path}: {exc}", file=sys.stderr)
            return None
        print(
            f"agentcheckup: recorded {len(report.findings)} finding(s) in {write_path}",
            file=sys.stderr,
        )

    read_path = getattr(args, "baseline", None)
    if not read_path:
        return report

    try:
        payload = json.loads(Path(read_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"agentcheckup: cannot read baseline {read_path}: {exc}", file=sys.stderr)
        return None

    entries = payload.get("findings") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        print(
            f"agentcheckup: {read_path} is not a baseline file (no findings array).",
            file=sys.stderr,
        )
        return None

    known = {
        entry.get("fingerprint") for entry in entries if isinstance(entry, dict)
    }
    kept = [finding for finding in report.findings if finding.fingerprint not in known]
    report.suppressed = len(report.findings) - len(kept)
    report.findings = kept
    return report


def _exit_code(report: Report, fail_on: str, min_score: int | None) -> int:
    if min_score is not None and report.score < min_score:
        return EXIT_FINDINGS
    if fail_on == "never":
        return EXIT_OK
    return EXIT_FINDINGS if report.exceeding(THRESHOLDS[fail_on]) else EXIT_OK


def _dedupe(servers: list[ServerConfig]) -> list[ServerConfig]:
    """Merge identical physical launch specs while keeping ALL client ownerships.

    Identity is the exact, case-sensitive launch spec (command, args, url, env,
    headers, transport, cwd, env passthrough). Two entries sharing a launch spec
    describe the *same physical server*: it is probed once, but must belong to
    every client that declared it rather than to whichever config was read first.

    ``env`` and ``headers`` are part of that spec. Values are compared only
    in-process (never hashed into fingerprints, logged or rendered). ``args``
    and ``url`` are deliberately NOT lowercased — paths, query values and CLI
    arguments are case-sensitive.
    """
    groups: dict[tuple, list[ServerConfig]] = {}
    for server in servers:
        groups.setdefault(server.launch_identity, []).append(server)

    out: list[ServerConfig] = []
    for _key, members in sorted(groups.items(), key=lambda kv: kv[0]):
        ordered_members = sorted(
            members,
            key=lambda s: (
                s.name,
                s.client,
                s.scope,
                str(s.source or ""),
                s.launch_identity,
            ),
        )
        rep = replace(ordered_members[0])
        known = sorted({m.client for m in ordered_members if m.client})
        has_unknown = any(not m.client for m in ordered_members)
        if has_unknown:
            # Unknown client could load alongside anything: keep conservative
            # empty client_set so unknown is never treated as disjoint.
            rep.client = ""
            rep.clients = frozenset()
        else:
            rep.client = known[0]
            rep.clients = frozenset(known)
        scopes = {m.scope for m in ordered_members}
        rep.scope = next(iter(scopes)) if len(scopes) == 1 else ""
        rep.instance = None
        out.append(rep)

    out.sort(
        key=lambda s: (
            s.name,
            s.launch_identity,
            tuple(sorted(s.clients)),
            s.client,
            s.scope,
        )
    )
    return out


def _assign_instances(servers: list[ServerConfig]) -> None:
    """Give every independent server a unique, deterministic instance key.

    Original names that appear exactly once (e.g. a literal ``fs#1``) are
    reserved FIRST and keep their plain name. Duplicate names then receive
    ``name#k`` skipping every reserved or already-used key, in a deterministic
    launch-identity order rather than input order — so renaming can never
    overwrite another server's entry in ``tools_by_server``.
    """
    counts = Counter(server.name for server in servers)
    reserved = {name for name, n in counts.items() if n == 1}
    used: set[str] = set(reserved)

    ordered = sorted(
        servers,
        key=lambda s: (
            s.name,
            s.launch_identity,
            tuple(sorted(s.clients)),
            s.client,
            s.scope,
            str(s.source or ""),
        ),
    )
    for server in ordered:
        if counts[server.name] == 1:
            server.instance = server.name

    next_idx: dict[str, int] = {}
    for server in ordered:
        if counts[server.name] == 1:
            continue
        k = next_idx.get(server.name, 1)
        while f"{server.name}#{k}" in used:
            k += 1
        server.instance = f"{server.name}#{k}"
        used.add(server.instance)
        next_idx[server.name] = k + 1


_SECRETISH = re.compile(r"(token|secret|password|passwd|api[_-]?key|credential|auth)", re.I)

#: Common credential prefixes, plus long opaque strings. The point is to catch
#: the value that follows `--api-key`, not the flag name itself.
_TOKENLIKE = re.compile(r"^(sk-|ghp_|gho_|ghs_|xox[bpas]-|AKIA|eyJ)[A-Za-z0-9_.-]{8,}$")


def _looks_like_secret(text: str) -> bool:
    if _TOKENLIKE.match(text):
        return True
    return len(text) >= 32 and re.fullmatch(r"[A-Za-z0-9_\-]+", text) is not None


def _display(text: str) -> str:
    """Quote an argument for reading, not for re-execution.

    shlex.quote is POSIX-shaped and produces `'"'"'` noise on Windows, which is
    where most of these configs live. This only has to be unambiguous to a human.
    """
    if not text or any(ch.isspace() for ch in text):
        return '"' + text.replace('"', '\\"') + '"'
    return text


def _redact(argv: list[str]) -> str:
    """Render a command line with credentials masked.

    ``--dry-run`` exists so a user can see what would be executed before allowing
    it; printing the token in that preview would defeat the point. The value is
    masked, not the flag, so `--api-key <redacted>` still says what is happening.
    """
    shown: list[str] = []
    redact_next = False
    for arg in argv:
        text = str(arg)
        if redact_next:
            shown.append("<redacted>")
            redact_next = False
            continue
        if "://" in text and not text.startswith("-"):
            # A positional URL argument: mask credentials in its query/userinfo
            # while keeping scheme/host/path readable.
            shown.append(redact_url(text))
            continue
        if _SECRETISH.search(text):
            if "=" in text:
                key = text.split("=", 1)[0]
                shown.append(f"{key}=<redacted>")
            else:
                shown.append(_display(text))
                redact_next = True
            continue
        shown.append("<redacted>" if _looks_like_secret(text) else _display(text))
    return " ".join(shown)


def _introspect_secrets(server: ServerConfig) -> list[str]:
    """Known credential values for scrubbing failure text (never rendered)."""
    secrets = server_secret_values(server.url, server.headers)
    env_vals = [v for k, v in server.env.items() if _SECRETISH.search(k) and len(v) >= 4]
    return sorted(set(secrets + env_vals), key=lambda s: (-len(s), s))


def _scrub_failure(exc: Exception, secrets: list[str]) -> str:
    lines = str(exc).splitlines()
    reason = lines[0][:200] if lines else "server failed"
    return sanitize_text(reason, secrets)


def _introspect(
    server: ServerConfig, timeout: float
) -> tuple[list[Tool], str | None, str | None]:
    """Read one server's tool list.

    A remote (``url``) server is introspected over HTTP; a stdio server is
    spawned. Returns ``(tools, failure_reason, partial_reason)`` — exactly one of
    ``tools`` (a list) or ``failure_reason`` is populated, so callers never have
    to guess which. Internal connection URLs are passed through unchanged;
    failure text is scrubbed of credentials before it can reach a report.
    """
    secrets = _introspect_secrets(server)
    if not server.command and not server.url:
        return [], "server has neither command nor url", None
    if not server.command:
        if server.transport in ("sse", "http+sse", "http-sse"):
            return [], (
                "legacy HTTP+SSE transport (type: sse) is not supported; "
                "point the config at a Streamable HTTP endpoint"
            ), None
        try:
            with HttpSession(server.url, timeout=timeout, headers=server.headers) as session:
                tools = session.list_tools()
        except (LoadError, ValueError) as exc:
            return [], _scrub_failure(exc, secrets), None
        return tools, None, session.partial_reason
    argv = [server.command, *server.args]
    try:
        with StdioSession(
            argv, timeout=timeout, env=_child_env(server), cwd=server.cwd
        ) as session:
            tools = session.list_tools()
    except (LoadError, ValueError) as exc:
        return [], _scrub_failure(exc, secrets), None
    return tools, None, session.partial_reason


def _run_audit(args: argparse.Namespace) -> int:
    configs = [] if args.no_discover else discover()

    # --client filters *discovered* configs. A file the user named with --config
    # is audited regardless: they already said they wanted it.
    if args.client:
        wanted = [name.lower() for name in args.client]
        configs = [
            location
            for location in configs
            if any(name in location.label.lower() for name in wanted)
        ]
        if not configs and not args.config:
            print(
                f"agentcheckup: no config matched --client {', '.join(args.client)}. "
                "Omit the flag to audit everything that was found.",
                file=sys.stderr,
            )
            return EXIT_USAGE

    for extra in args.config:
        path = Path(extra)
        # A missing explicit config is a *visible load failure* (not_found), not
        # a silent skip and not an immediate abort: the other configs still get
        # audited, and --require-complete can see the failure in the report.
        configs.append(ConfigLocation("explicit", path, "explicit", "explicit"))

    if not configs:
        print(
            "agentcheckup: no MCP client config found.\n"
            "Looked for Claude Desktop, Claude Code, Cursor, Windsurf, Cline and\n"
            "project-local .mcp.json / .cursor/mcp.json / .vscode/mcp.json.\n"
            "Point it at one explicitly: agentcheckup audit --config path/to/config.json",
            file=sys.stderr,
        )
        return EXIT_USAGE

    # Per-audit structured load results. No module-level state is consulted, so
    # consecutive audits in one process cannot cross-contaminate diagnostics.
    declarations: list[ServerConfig] = []
    diagnostics: list[dict] = []
    configs_loaded = 0
    configs_failed = 0
    for location in configs:
        result = load_config(
            location.path,
            location.label,
            client=location.client,
            scope=location.scope,
        )
        declarations.extend(result.servers)
        diag = result.diagnostic
        diagnostics.append(diag.as_dict())
        if diag.ok:
            configs_loaded += 1
        else:
            configs_failed += 1
            print(
                f"agentcheckup: could not read config {diag.label} ({diag.path}): "
                f"{diag.status} — {diag.detail}",
                file=sys.stderr,
            )

    # Scope resolution happens on *declarations* (per client + name), before
    # physical launch-spec merging, so a shadowed entry cannot be merged away
    # together with the winner and the AGT205 note stays accurate.
    kept, shadowed = resolve_scopes(declarations)
    servers = _dedupe(kept)
    # Instance keys are assigned once, after scope resolution, so tools fetched
    # below are keyed by the final identity (no renumbering mismatch).
    _assign_instances(servers)

    if not servers and configs_failed == 0:
        print("agentcheckup: configs found, but none declare an MCP server.", file=sys.stderr)
        return EXIT_USAGE

    if getattr(args, "dry_run", False):
        print(f"Would probe {len(servers)} server(s) from {configs_loaded} config(s):")
        print()
        for server in servers:
            if not server.command:
                headers = ""
                if server.headers:
                    # Header *names* only: values are credentials.
                    headers = "  headers: " + ", ".join(sorted(server.headers))
                print(
                    f"  {server.key:20} (http) {redact_url(server.url or '')}{headers}"
                )
                continue
            print(f"  {server.key:20} {_redact([server.command, *server.args])}")
        print()
        print("Nothing was executed.")
        print("Re-run without --dry-run to probe them, or add --no-spawn to audit")
        print("the configuration only.")
        return EXIT_OK

    if not args.no_spawn and not getattr(args, "dry_run", False) and not args.probe:
        print(
            f"agentcheckup: probing {len(servers)} server(s) from your config "
            "(stdio processes and remote URLs). Pass --probe to acknowledge, "
            "--dry-run to see what runs, or --no-spawn to audit the config only.",
            file=sys.stderr,
        )

    tools_by_server: dict[str, list] = {}
    failures: dict[str, str] = {}
    partial: dict[str, str] = {}

    if args.no_spawn:
        # Config-only mode: no tools, so no tool or conflict findings.
        for server in servers:
            failures[server.key] = "not started (--no-spawn)"
    else:
        for server in servers:
            tools, failure, partial_reason = _introspect(
                server, _server_timeout(args, server)
            )
            if failure is not None:
                failures[server.key] = failure
                continue
            tools_by_server[server.key] = tools
            if partial_reason:
                partial[server.key] = partial_reason

    report = lint_audit(
        servers,
        tools_by_server,
        failures={} if args.no_spawn else failures,
        source=f"{len(configs)} config(s)",
        partial=partial,
        shadowed=shadowed,
        max_soft_pairs=getattr(args, "max_soft_pairs", 60_000),
        soft_enabled=not args.no_spawn,
        configs_requested=len(configs),
        configs_loaded=configs_loaded,
        configs_failed=configs_failed,
        config_diagnostics=diagnostics,
        scope_declarations=kept,
        token_breakdown=args.token_breakdown,
        max_manifest_tokens=args.max_manifest_tokens,
    )
    report = _apply_baseline(report, args)
    if report is None:
        return EXIT_USAGE
    _emit(report, args)
    code = _exit_code(report, args.fail_on, args.min_score)
    if report.manifest_budget_status in ("incomplete", "exceeded"):
        reason = (
            "incomplete configuration or tool lists"
            if not report.manifest_complete
            else f"estimated {report.tokens} tokens exceeds limit {report.max_manifest_tokens}"
        )
        print(f"agentcheckup: --max-manifest-tokens: {reason}.", file=sys.stderr)
        code = EXIT_FINDINGS
    if getattr(args, "require_complete", False) and _is_incomplete_for_strict(report):
        print(
            "agentcheckup: --require-complete: analysis is incomplete (a config "
            "failed to load or had invalid structure, a server was unverified or "
            "partial, or conflict analysis is partial/disabled).",
            file=sys.stderr,
        )
        return EXIT_FINDINGS
    if configs_failed and args.fail_on != "never" and code == EXIT_OK:
        # A config we could not read is an audit failure even with no findings.
        return EXIT_FINDINGS
    return code


def _is_incomplete_for_strict(report: Report) -> bool:
    """Strict completeness for --require-complete.

    Fails on unreadable config files, servers whose tool list was missing or cut
    short, and partial or disabled conflict analysis. ``not_applicable`` is not a
    failure when every configured server was inspected (e.g. a single-server
    audit): there simply were no cross-server pairs to compare.
    """
    if report.configs_failed > 0:
        return True
    if report.servers_unverified > 0 or report.servers_partial > 0:
        return True
    ca = report.conflict_analysis
    return ca is not None and ca.status in ("partial", "disabled")


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    # `agentcheckup` with no arguments is the whole point: one command, full audit.
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        argv = ["audit", *argv]

    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "audit" and args.max_manifest_tokens is not None and (
        args.no_spawn or args.dry_run
    ):
        parser.error("--max-manifest-tokens cannot be combined with --no-spawn or --dry-run")

    if (
        args.command == "audit"
        and getattr(args, "require_complete", False)
        and (args.no_spawn or args.dry_run)
    ):
        parser.error(
            "--require-complete cannot be combined with --no-spawn or --dry-run "
            "(neither inspects server tools)"
        )

    if args.command == "rules":
        print(render_rule_list())
        return EXIT_OK

    if args.command == "audit":
        return _run_audit(args)

    try:
        if args.command == "scan":
            if sum(1 for value in (args.path, args.cmd, args.url) if value) != 1:
                parser.error("scan needs exactly one of: a JSON path, --cmd, or --url")
            if args.cmd:
                with StdioSession(args.cmd) as session:
                    tools = session.list_tools()
                report = lint_tools(tools, source=f"cmd: {sanitize_text(args.cmd)}")
            elif args.url:
                with HttpSession(args.url, timeout=args.timeout or 30.0) as session:
                    tools = session.list_tools()
                report = lint_tools(tools, source=f"url: {redact_url(args.url)}")
            else:
                path = Path(args.path)
                report = lint_tools(load_from_file(path), source=str(path))
        else:
            path = Path(args.path)
            report = lint_servers(servers_from_config(path), source=str(path))
    except LoadError as exc:
        print(f"agentcheckup: {sanitize_text(str(exc))}", file=sys.stderr)
        return EXIT_USAGE

    report = _apply_baseline(report, args)
    if report is None:
        return EXIT_USAGE
    _emit(report, args)
    return _exit_code(report, args.fail_on, args.min_score)


if __name__ == "__main__":
    raise SystemExit(main())
