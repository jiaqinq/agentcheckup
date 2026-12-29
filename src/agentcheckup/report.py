"""Render a Report as text, JSON, or SARIF."""

from __future__ import annotations

import json
import unicodedata
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import rules as _rules
from .conflicts import MAX_PER_GROUP
from .engine import Report
from .http import sanitize_text
from .models import INFO_CAP, Finding, Severity

__version__ = "0.12.0"

SARIF_LEVEL = {
    Severity.ERROR: "error",
    Severity.WARNING: "warning",
    Severity.INFO: "note",
}

INVISIBLE = frozenset("\u200b\u200c\u200d\u2060\ufeff")


def display(text: str) -> str:
    """Make invisible characters visible in terminal output.

    A finding about hidden text is useless if the report itself renders it
    invisibly - the reviewer would see an empty-looking name and move on.
    """
    out: list[str] = []
    for ch in text:
        if ch in INVISIBLE or unicodedata.category(ch) == "Cf":
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return "".join(out)


def _rule_metadata() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rule in [*_rules.TOOL_RULES, *_rules.SUITE_RULES, *_rules.CONFIG_RULES]:
        out.append(
            {
                "id": rule.id,
                "name": rule.id,
                "shortDescription": {"text": rule.title},
                "defaultConfiguration": {"level": SARIF_LEVEL[rule.severity]},
            }
        )
    return sorted(out, key=lambda r: r["id"])


def _finding_lines(findings: list[Finding], verbose: bool) -> list[str]:
    out: list[str] = []
    for finding in findings:
        target = f"  [{display(finding.tool)}]" if finding.tool else ""
        out.append(f"    {finding.rule}  {finding.message}{target}")
        if finding.hint:
            out.append(f"            fix: {finding.hint}")
        if verbose and finding.where:
            out.append(f"            at:  {finding.where}")
    return out


def rule_title(rule_id: str) -> str:
    for rule in [*_rules.TOOL_RULES, *_rules.SUITE_RULES, *_rules.CONFIG_RULES]:
        if rule.id == rule_id:
            return rule.title
    return ""


def _nudge_lines(findings: list[Finding]) -> list[str]:
    """Collapse info findings into one line per rule.

    Measured on the three official MCP servers: 68 info findings across 18 tools,
    most from rules that fire on nearly every tool. Printed individually they
    bury the two findings that matter, and a report nobody reads is a report
    nobody acts on.
    """
    by_rule: dict[str, list[Finding]] = {}
    for finding in findings:
        by_rule.setdefault(finding.rule, []).append(finding)

    out: list[str] = []
    for rule, group in sorted(by_rule.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        title = rule_title(rule) or group[0].message
        out.append(f"    {rule}  {title}  ({len(group)})")
        names = [display(f.tool) for f in group if f.tool]
        if names:
            preview = ", ".join(names[:3])
            if len(names) > 3:
                preview += f", +{len(names) - 3} more"
            out.append(f"            {preview}")
    return out


#: A rule that fires on this many tools is one root cause, not N problems.
AGGREGATE_AT = 5


def _serious_lines(findings: list[Finding], verbose: bool) -> list[str]:
    """Individual findings, except for rules that repeat: those collapse.

    The official git server produced 12 identical "parameter has no description"
    warnings, one per tool. Twelve near-identical lines hide everything else,
    while one line naming all twelve tools is both shorter and more actionable.
    """
    by_rule: dict[str, list[Finding]] = {}
    for finding in findings:
        by_rule.setdefault(finding.rule, []).append(finding)

    ordered = sorted(
        by_rule.items(),
        key=lambda kv: (-kv[1][0].severity.rank, -len(kv[1]), kv[0]),
    )

    out: list[str] = []
    for rule, group in ordered:
        if len(group) < AGGREGATE_AT:
            out.extend(_finding_lines(group, verbose))
            continue

        title = rule_title(rule) or group[0].message
        out.append(f"    {rule}  {title}  ({len(group)} tools)")
        names = [display(f.tool) for f in group if f.tool]
        if names:
            preview = ", ".join(names[:4])
            if len(names) > 4:
                preview += f", +{len(names) - 4} more"
            out.append(f"            {preview}")
        hint = next((f.hint for f in group if f.hint), "")
        if hint:
            out.append(f"            fix: {hint}")
    return out


def _conflict_analysis_lines(report: Report) -> list[str]:
    """Compact status block for conflict analysis, kept separate from coverage."""
    ca = report.conflict_analysis
    if ca is None:
        return []
    if ca.status == "not_applicable":
        return ["conflict analysis: not applicable (fewer than 2 servers returned tools)"]
    if ca.status == "disabled":
        reason = "--max-soft-pairs 0" if ca.soft_pair_budget == 0 else "--no-spawn"
        return [f"conflict analysis: disabled ({reason})"]

    lines = [f"conflict analysis: {ca.status}"]
    if ca.soft_analysis_enabled:
        lines.append(f"soft comparisons: {ca.soft_pairs_scored:,} / {ca.soft_pair_budget:,}")
        lines.append(
            f"soft work: {ca.soft_bucket_visits:,} bucket(s), "
            f"{ca.soft_candidate_visits:,} candidate visit(s), "
            f"{ca.soft_unique_candidates:,} unique candidate(s), "
            f"{ca.soft_skipped_candidates:,} skipped, "
            f"{ca.soft_findings_emitted:,} AGT203 finding(s) emitted"
        )
        if ca.soft_analysis_truncated:
            if ca.soft_truncation_reason == "work_budget":
                lines.append(
                    "note: additional tool overlaps may not have been evaluated "
                    f"(soft work budget of {ca.soft_work_budget:,} candidate checks "
                    f"reached; soft comparison scoring budget was {ca.soft_pair_budget:,})."
                )
            else:
                lines.append(
                    "note: additional tool overlaps may not have been evaluated "
                    f"(soft comparison scoring budget of {ca.soft_pair_budget:,} "
                    "comparisons reached; work budget was not the cause)."
                )
    if ca.group_output_truncated:
        lines.append(
            f"conflict output: truncated ({ca.truncated_groups} group(s) exceeded "
            f"the per-group limit of {MAX_PER_GROUP})"
        )
    return lines


def _completeness_notes(report: Report) -> list[str]:
    notes: list[str] = []
    for reason in report.completeness_reasons:
        if reason == "config_load_failed":
            notes.append(f"{report.configs_failed} config file(s) failed to load or had invalid structure")
        elif reason == "no_servers_verified":
            notes.append(f"no servers were verified ({report.servers_inspected}/{report.server_count})")
        elif reason == "partial_server_coverage":
            notes.append(
                f"only {report.servers_inspected}/{report.server_count} servers verified "
                "(limited coverage)"
            )
        elif reason == "partial_tool_lists":
            notes.append(f"{report.servers_partial} server(s) returned partial tool lists")
        elif reason == "conflict_analysis_disabled":
            notes.append("conflict analysis disabled")
        elif reason == "conflict_analysis_partial":
            ca = report.conflict_analysis
            detail = ""
            if ca is not None and ca.soft_analysis_truncated:
                detail = (
                    "work budget reached" if ca.soft_truncation_reason == "work_budget"
                    else "scoring budget reached"
                )
            notes.append(f"conflict analysis partial{f' ({detail})' if detail else ''}")
    return notes


def _manifest_lines(report: Report, verbose: bool) -> list[str]:
    lines = []
    if report.max_manifest_tokens is not None:
        lines.append(
            f"manifest budget: {report.manifest_budget_status} "
            f"(limit {report.max_manifest_tokens:,} tokens)"
        )
    rows = report.token_breakdown
    if rows:
        lines.append("manifest tokens by server (estimated from observed tools):")
        shown = rows if verbose else rows[:10]
        for row in shown:
            estimate = (
                "unknown"
                if row.estimated_tokens is None
                else f"~{row.estimated_tokens:,} tokens, {row.tool_count} tool(s)"
            )
            lines.append(f"    {row.server!r}: {estimate} [{row.status}]")
        if len(shown) < len(rows):
            lines.append(f"    +{len(rows) - len(shown)} more (use --verbose for all servers)")
        if sum(row.estimated_tokens or 0 for row in rows) != report.tokens:
            lines.append("    Each estimate is rounded separately. The total uses one combined list.")
    return lines


def render_text(report: Report, verbose: bool = False) -> str:
    lines: list[str] = []
    if report.kind == "audit":
        estimate = f"~{report.tokens:,} manifest tokens"
        if not report.manifest_complete:
            estimate = estimate + " (partial)" if report.servers_inspected else "manifest unknown"
        lines.append(
            f"agentcheckup {__version__}  |  {report.server_count} server(s)  |  "
            f"{report.tool_count} tool(s)  |  {estimate}"
        )
    elif report.kind == "config":
        lines.append(f"agentcheckup {__version__}  |  {report.tool_count} server(s)")
    else:
        lines.append(
            f"agentcheckup {__version__}  |  {report.tool_count} tool(s)  |  "
            f"~{report.tokens:,} manifest tokens"
        )
    if report.source:
        lines.append(f"source: {report.source}")

    if report.suppressed:
        lines.append(f"baseline: {report.suppressed} known finding(s) withheld")

    if report.kind == "audit" and report.server_count:
        detail = f"{report.servers_unverified} unverified"
        if report.servers_partial:
            detail = f"{report.servers_partial} partial, {detail}"
        lines.append(
            f"coverage: {report.servers_inspected}/{report.server_count} server(s) "
            f"inspected ({report.coverage:.0%}), {detail}"
        )

    if report.kind == "audit" and report.configs_requested:
        lines.append(
            f"configs: {report.configs_loaded}/{report.configs_requested} config(s) "
            f"loaded ({report.configs_failed} failed)"
        )

    lines.extend(_conflict_analysis_lines(report))
    lines.extend(_manifest_lines(report, verbose))

    if report.configs_failed > 0:
        lines.append("config errors (not hidden by baseline):")
        for diag in report.config_diagnostics:
            if diag.get("ok"):
                continue
            label = diag.get("label", "")
            dpath = diag.get("path", "")
            lines.append(
                f"    {diag.get('status', 'error')}: {label} ({dpath}) — "
                f"{sanitize_text(str(diag.get('detail', '')))}"
            )

    counts = report.counts()
    summary = "  ".join(f"{counts[s.value]} {s.value}" for s in Severity if counts[s.value])
    budget_failed = report.manifest_budget_status in ("exceeded", "incomplete")
    if not summary:
        summary = "no rule findings" if budget_failed else "clean"
    lines.append("")
    grade_label = f"{report.grade} (provisional)" if report.provisional else report.grade
    lines.append(
        f"  Grade {grade_label:<2}   Score {report.score:>3}/100   "
        f"{summary}"
    )
    notes = _completeness_notes(report)
    if report.provisional:
        lines.append(
            "  Result: INCOMPLETE — limited coverage or partial analysis; "
            "score and grade above are provisional, not a final pass."
        )
        if notes:
            lines.append("  Why: " + "; ".join(notes) + ".")
    elif report.kind == "audit" and report.conflict_analysis is not None and report.conflict_analysis.status == "not_applicable":
        lines.append(
            "  Result: limited scope — cross-server conflict analysis not applicable "
            "(fewer than 2 servers returned tools)."
        )
    lines.append("")

    if not report.findings:
        if budget_failed:
            lines.append("  Manifest budget check failed.")
        elif report.kind != "audit":
            lines.append("  No findings. Ship it.")
        elif report.suppressed:
            suffix = (
                "Coverage and analysis completed, but baseline previously recorded findings."
                if report.analysis_complete
                else "Analysis is still incomplete — baseline does not verify unchecked items."
            )
            lines.append(f"  No new findings after baseline ({report.suppressed} known finding(s) withheld). {suffix}")
        elif (
            report.analysis_complete
            and report.conflict_analysis is not None
            and report.conflict_analysis.status == "complete"
        ):
            lines.append("  No findings. Ship it.")
        elif report.conflict_analysis is not None and report.conflict_analysis.status == "not_applicable" and not notes:
            lines.append("  No issues found, but cross-server conflict analysis was not applicable (fewer than 2 servers).")
        else:
            lines.append("  No issues detected in the checks that ran; this is not a complete clean pass.")
        return "\n".join(lines)

    ordered = report.sorted_findings()
    serious = [f for f in ordered if f.severity is not Severity.INFO]
    nudges = [f for f in ordered if f.severity is Severity.INFO]

    if report.kind == "audit":
        # Two sections, because they answer different questions: "will my agent
        # pick the wrong tool?" and "is my setup unsafe?".
        conflicts = [f for f in serious if f.rule.startswith("AGT2")]
        risks = [f for f in serious if not f.rule.startswith("AGT2")]
        if conflicts:
            lines.append(f"  CONFLICTS ({len(conflicts)})")
            lines.extend(_finding_lines(conflicts, verbose))
            lines.append("")
        if risks:
            lines.append(f"  RISKS ({len(risks)})")
            lines.extend(_serious_lines(risks, verbose))
    else:
        for severity in (Severity.ERROR, Severity.WARNING):
            group = [f for f in serious if f.severity is severity]
            if not group:
                continue
            lines.append(f"  {severity.value.upper()}")
            lines.extend(_serious_lines(group, verbose))

    if nudges:
        rules = len({f.rule for f in nudges})
        lines.append("")
        lines.append(
            f"  NUDGES ({len(nudges)} across {rules} rule(s), "
            f"penalty capped at {INFO_CAP} before scaling)"
        )
        lines.extend(_nudge_lines(nudges))

    lines.append("")
    lines.append("  Rule docs: https://github.com/jiaqinq/agentcheckup#rules")
    return "\n".join(lines)


def _manifest_fields(report: Report, *, sarif: bool = False) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if report.token_breakdown is not None:
        fields["tokenBreakdown" if sarif else "token_breakdown"] = [
            asdict(row) for row in report.token_breakdown
        ]
    if report.max_manifest_tokens is not None:
        fields["manifestBudget" if sarif else "manifest_budget"] = {
            "limit": report.max_manifest_tokens,
            "estimated_tokens": report.tokens,
            "status": report.manifest_budget_status,
        }
    return fields


def render_json(report: Report) -> str:
    payload = {
        "version": __version__,
        "source": report.source,
        "server_count": report.server_count,
        "tool_count": report.tool_count,
        "servers_inspected": report.servers_inspected,
        "servers_unverified": report.servers_unverified,
        "servers_partial": report.servers_partial,
        "suppressed": report.suppressed,
        "coverage": round(report.coverage, 3),
        "estimated_tokens": report.tokens,
        "score": report.score,
        "grade": report.grade,
        "provisional": report.provisional,
        "analysis_complete": report.analysis_complete,
        "completeness_reasons": report.completeness_reasons,
        "configs_requested": report.configs_requested,
        "configs_loaded": report.configs_loaded,
        "configs_failed": report.configs_failed,
        "config_diagnostics": report.config_diagnostics,
        "counts": report.counts(),
        "findings": [f.as_dict() for f in report.sorted_findings()],
    }
    if report.conflict_analysis is not None:
        payload["conflict_analysis"] = report.conflict_analysis.as_dict()
    payload.update(_manifest_fields(report))
    return json.dumps(payload, indent=2, ensure_ascii=False)


#: Placeholder artifact for reports that did not come from one file.
SARIF_FALLBACK_URI = "mcp-tools.json"


def _sarif_uri(source: str) -> str:
    """Turn a report source into a URI reference a SARIF consumer can resolve.

    The schema types ``artifactLocation.uri`` as ``uri-reference``, and a Windows
    path is not one: backslashes are not path separators in a URI, and a drive
    letter reads as a scheme. GitHub code scanning then cannot map the result to
    a file, which is the whole point of uploading SARIF.

    Absolute paths outside the working tree keep only their file name — a path
    the consumer cannot see is worse than a short one it can.
    """
    text = (source or "").strip()
    if not text or text.startswith("cmd:") or text.endswith("config(s)"):
        return SARIF_FALLBACK_URI

    # A backslash is not a URI path separator on any platform, so normalise it
    # before asking Path what this is. On POSIX a backslash is an ordinary
    # filename character, which is exactly why this cannot be left to Path.
    text = text.replace("\\", "/")

    try:
        path = Path(text)
        if path.is_absolute():
            try:
                path = path.resolve().relative_to(Path.cwd().resolve())
            except ValueError:
                path = Path(path.name)
        elif len(text) > 2 and text[1] == ":" and text[0].isalpha():
            # A Windows path on a POSIX host: Path will not call it absolute,
            # and the drive letter would read as a URI scheme.
            path = Path(text.rsplit("/", 1)[-1])
    except (OSError, ValueError):
        return SARIF_FALLBACK_URI
    return path.as_posix()


def render_sarif(report: Report) -> str:
    """SARIF 2.1.0 so findings show up in GitHub code scanning for free."""
    uri = _sarif_uri(report.source)
    results: list[dict[str, Any]] = []
    for finding in report.sorted_findings():
        result: dict[str, Any] = {
            "ruleId": finding.rule,
            "level": SARIF_LEVEL[finding.severity],
            "message": {"text": finding.message + (f" ({finding.tool})" if finding.tool else "")},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": uri},
                        "region": {"startLine": 1, "startColumn": 1},
                    }
                }
            ],
        }
        if finding.hint:
            # No `fixes`: a fix must name edits to a file, and this tool never
            # edits one. An empty array is schema-legal and says nothing.
            result["properties"] = {"hint": finding.hint}
        results.append(result)

    payload = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "agentcheckup",
                        "version": __version__,
                        "informationUri": "https://github.com/jiaqinq/agentcheckup",
                        "rules": _rule_metadata(),
                    }
                },
                "results": results,
            }
        ],
    }
    properties: dict[str, Any] = {
        "analysisComplete": report.analysis_complete,
        "provisional": report.provisional,
        "configsRequested": report.configs_requested,
        "configsLoaded": report.configs_loaded,
        "configsFailed": report.configs_failed,
    }
    if report.config_diagnostics:
        properties["configDiagnostics"] = report.config_diagnostics
    if report.conflict_analysis is not None:
        properties["conflictAnalysis"] = report.conflict_analysis.as_dict()
    properties.update(_manifest_fields(report, sarif=True))
    payload["runs"][0]["properties"] = properties
    return json.dumps(payload, indent=2, ensure_ascii=False)


def render_rule_list() -> str:
    lines = ["Tool rules", "----------"]
    for rule in sorted(_rules.TOOL_RULES, key=lambda r: r.id):
        lines.append(f"  {rule.id}  {rule.severity.value:<7}  {rule.title}")
    lines.append("")
    lines.append("Suite rules (need the whole manifest)")
    lines.append("------------------------------------")
    for rule in sorted(_rules.SUITE_RULES, key=lambda r: r.id):
        lines.append(f"  {rule.id}  {rule.severity.value:<7}  {rule.title}")
    lines.append("")
    lines.append("Config rules")
    lines.append("------------")
    for rule in sorted(_rules.CONFIG_RULES, key=lambda r: r.id):
        lines.append(f"  {rule.id}  {rule.severity.value:<7}  {rule.title}")
    return "\n".join(lines)
