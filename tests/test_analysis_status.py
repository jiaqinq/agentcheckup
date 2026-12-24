"""Conflict-analysis completeness reporting, flags, and output compatibility.

Isolation: every CLI audit here passes ``--no-discover --config <synthetic>`` AND
monkeypatches ``cli._introspect`` to synthetic data (or uses ``--no-spawn``).
No real config is discovered, no real server is spawned or contacted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentcheckup import cli
from agentcheckup.engine import Report, lint_audit
from agentcheckup.models import ServerConfig, Tool
from agentcheckup.report import render_json, render_sarif, render_text

DESC = "Read a document from the workspace and return its contents."


def mk_servers(n: int, prefix: str = "srv", client: str = "") -> list[ServerConfig]:
    return [
        ServerConfig(
            name=f"{prefix}{i}",
            command="python",
            args=["synthetic"],
            client=client,
            scope="user" if client else "",
        )
        for i in range(n)
    ]


def mk_tool(name: str, desc: str = DESC) -> Tool:
    return Tool.from_raw({"name": name, "description": desc, "inputSchema": {"type": "object"}})


def write_cfg(tmp_path: Path, servers: list[ServerConfig]) -> Path:
    # Distinct args per server so _dedupe does not merge them into one instance.
    payload = {
        "mcpServers": {
            s.name: {"command": s.command or "python", "args": ["-s", s.name]}
            for s in servers
        }
    }
    path = tmp_path / "synthetic_mcp.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def patch_introspect(monkeypatch, mapping: dict[str, list[Tool]], failures: dict[str, str] | None = None):
    failures = failures or {}

    def fake(server, timeout):
        if server.name in failures:
            return [], failures[server.name], None
        return list(mapping.get(server.name, [])), None, None

    monkeypatch.setattr(cli, "_introspect", fake)


# --------------------------------------------------------------------------- #
# Status semantics
# --------------------------------------------------------------------------- #


def test_e01_complete_analysis_text_and_json():
    servers = mk_servers(2)
    report = lint_audit(
        servers,
        {servers[0].name: [mk_tool("read_file")], servers[1].name: [mk_tool("write_file")]},
    )
    assert report.conflict_analysis is not None
    assert report.conflict_analysis.status == "complete"
    text = render_text(report)
    assert "conflict analysis: complete" in text
    assert "soft comparisons:" in text


def test_e02_partial_budget_analysis_is_distinguishable_from_server_coverage():
    # All servers return tools (coverage 100%), but soft budget is tiny.
    servers = mk_servers(8)
    tools_by = {
        s.name: [mk_tool(f"read_doc_{i}", DESC) for i in range(20)] for s in servers
    }
    report = lint_audit(servers, tools_by, max_soft_pairs=5)
    assert report.coverage == 1.0  # servers fully inspected
    ca = report.conflict_analysis
    assert ca is not None and ca.status == "partial" and ca.soft_analysis_truncated
    assert ca.soft_pairs_scored == 5
    text = render_text(report)
    assert "coverage: 8/8" in text
    assert "conflict analysis: partial" in text
    assert "5 / 5" in text
    assert "may not have been evaluated" in text


def test_group_output_truncation_reported_separately():
    servers = mk_servers(25)
    tools_by = {s.name: [mk_tool("read_file")] for s in servers}
    report = lint_audit(servers, tools_by, max_soft_pairs=10)
    ca = report.conflict_analysis
    assert ca is not None
    assert ca.group_output_truncated is True
    text = render_text(report)
    assert "conflict output: truncated" in text


@pytest.mark.parametrize(
    ("n_servers", "soft_enabled", "max_pairs", "expected"),
    [
        (2, False, 60000, "disabled"),  # E06 --no-spawn style
        (2, True, 0, "disabled"),  # user disabled soft budget
        (0, True, 60000, "not_applicable"),  # E09 zero tools / all failed
        (1, True, 60000, "not_applicable"),  # E10 single server -> nothing cross-server
        (2, True, 60000, "complete"),  # E01 normal
    ],
)
def test_status_disabled_not_applicable_complete(n_servers, soft_enabled, max_pairs, expected):
    servers = mk_servers(max(n_servers, 2))
    tools_by = {s.name: [mk_tool(f"read_file_{s.name}")] for s in servers[:n_servers]}
    report = lint_audit(servers[: max(n_servers, 2)] if n_servers else [], tools_by, soft_enabled=soft_enabled, max_soft_pairs=max_pairs)
    assert report.conflict_analysis is not None
    assert report.conflict_analysis.status == expected


def test_e07_partial_server_failure_is_separate_from_conflict_status():
    servers = mk_servers(3)
    tools_by = {
        servers[0].name: [mk_tool("read_alpha")],
        servers[1].name: [mk_tool("write_beta")],
    }
    report = lint_audit(
        servers, tools_by, failures={servers[2].name: "exited with code 1"}
    )
    # Server failure expressed via coverage and AGT105, not fabricated into findings.
    assert report.servers_unverified == 1
    assert any(f.rule == "AGT105" for f in report.findings)
    assert report.conflict_analysis is not None
    assert report.conflict_analysis.status == "complete"


def test_e08_all_servers_fail_not_applicable():
    servers = mk_servers(2)
    report = lint_audit(
        servers, {}, failures={s.name: "boom" for s in servers}
    )
    assert report.conflict_analysis is not None
    assert report.conflict_analysis.status == "not_applicable"


# --------------------------------------------------------------------------- #
# Output formats, baseline, exit codes
# --------------------------------------------------------------------------- #


def test_e03_json_keeps_all_existing_fields_and_adds_conflict_analysis():
    report = lint_audit(mk_servers(1), {"srv0": [mk_tool("read_file")]})
    payload = json.loads(render_json(report))
    for key in (
        "version", "source", "server_count", "tool_count", "servers_inspected",
        "servers_unverified", "servers_partial", "suppressed", "coverage",
        "estimated_tokens", "score", "grade", "counts", "findings",
    ):
        assert key in payload
    ca = payload["conflict_analysis"]
    assert set(
        [
            "soft_analysis_enabled",
            "soft_pair_budget",
            "soft_pairs_scored",
            "soft_analysis_truncated",
            "group_output_truncated",
            "truncated_groups",
            "status",
        ]
    ) <= set(ca)


def test_scan_json_has_no_conflict_analysis_key():
    report = Report(findings=[], tool_count=1, kind="tools")
    assert "conflict_analysis" not in json.loads(render_json(report))


def test_e04_sarif_is_valid_and_carries_metadata_not_fake_results():
    servers = mk_servers(25)
    tools_by = {s.name: [mk_tool("read_file")] for s in servers}
    report = lint_audit(servers, tools_by)
    sarif = json.loads(render_sarif(report))
    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["name"] == "agentcheckup"
    results = run["results"]
    assert all(r["ruleId"].startswith("AGT") for r in results)
    assert "conflictAnalysis" in run.get("properties", {})
    assert run["properties"]["conflictAnalysis"]["group_output_truncated"] is True
    # Truncation itself never became a fake SARIF result.
    assert not any("truncat" in r["message"]["text"].lower() for r in results)


def test_e05_baseline_cannot_hide_truncation_or_unverified_status(tmp_path, capsys, monkeypatch):
    servers = mk_servers(25)
    tools_by = {s.name: [mk_tool("read_file")] for s in servers}
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)
    baseline = tmp_path / "baseline.json"

    # First run: record baseline of current findings.
    code1 = cli.main(
        [
            "audit", "--no-discover", "--config", str(cfg),
            "--write-baseline", str(baseline), "--fail-on", "never", "--format", "json",
        ]
    )
    assert code1 == 0
    capsys.readouterr()

    # Second run with baseline: findings suppressed, truncation still reported.
    cli.main(
        [
            "audit", "--no-discover", "--config", str(cfg),
            "--baseline", str(baseline), "--max-soft-pairs", "1", "--format", "json",
        ]
    )
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["suppressed"] > 0
    assert payload["conflict_analysis"]["group_output_truncated"] is True
    # Soft budget=1 with remaining overlaps -> partial despite clean findings.
    assert payload["conflict_analysis"]["status"] == "partial"


def test_e05_baseline_text_shows_partial_even_with_zero_findings(tmp_path, capsys, monkeypatch):
    servers = mk_servers(6)
    tools_by = {
        s.name: [mk_tool(f"read_doc_{i}", DESC) for i in range(10)] for s in servers
    }
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)
    baseline = tmp_path / "baseline.json"
    cli.main(
        ["audit", "--no-discover", "--config", str(cfg), "--write-baseline", str(baseline), "--fail-on", "never", "--max-soft-pairs", "1"]
    )
    capsys.readouterr()
    code = cli.main(
        ["audit", "--no-discover", "--config", str(cfg), "--baseline", str(baseline), "--max-soft-pairs", "1"]
    )
    text = capsys.readouterr().out
    assert code == 0  # baseline hides findings; truncation does not change default exit code
    assert "conflict analysis: partial" in text


def test_e06_cli_no_spawn_reports_disabled_and_default_exit_code(tmp_path, capsys):
    cfg = write_cfg(tmp_path, mk_servers(2))
    code = cli.main(["audit", "--no-discover", "--config", str(cfg), "--no-spawn"])
    out = capsys.readouterr().out
    assert code == 0
    assert "conflict analysis: disabled" in out


def test_e11_default_exit_codes_unchanged_by_partial_analysis(tmp_path, capsys, monkeypatch):
    servers = mk_servers(8)
    # Distinct names and signatures across servers -> only AGT203 (warnings) possible.
    tools_by = {
        s.name: [mk_tool(f"read_doc_{s.name}_{k}", DESC) for k in range(15)]
        for s in servers
    }
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)
    code = cli.main(["audit", "--no-discover", "--config", str(cfg), "--max-soft-pairs", "2"])
    out = capsys.readouterr().out
    assert "conflict analysis: partial" in out
    # Only warning-level soft findings -> default --fail-on error still exits 0.
    assert code == 0


def test_e12_require_complete_fails_on_partial_budget(tmp_path, capsys, monkeypatch):
    servers = mk_servers(8)
    tools_by = {s.name: [mk_tool(f"read_doc_{i}", DESC) for i in range(15)] for s in servers}
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)
    code = cli.main(
        [
            "audit", "--no-discover", "--config", str(cfg),
            "--max-soft-pairs", "2", "--require-complete", "--fail-on", "never",
        ]
    )
    capsys.readouterr()
    assert code == 1  # uses existing EXIT_FINDINGS, not a new exit code


def test_e12_require_complete_passes_on_complete_run(tmp_path, capsys, monkeypatch):
    servers = mk_servers(2)
    tools_by = {servers[0].name: [mk_tool("read_alpha")], servers[1].name: [mk_tool("write_beta")]}
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)
    code = cli.main(
        ["audit", "--no-discover", "--config", str(cfg), "--require-complete", "--format", "json"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["conflict_analysis"]["status"] == "complete"


def test_e12_require_complete_fails_when_server_unverified(tmp_path, capsys, monkeypatch):
    servers = mk_servers(2)
    tools_by = {servers[0].name: [mk_tool("read_alpha")]}
    patch_introspect(monkeypatch, tools_by, failures={servers[1].name: "connection refused"})
    cfg = write_cfg(tmp_path, servers)
    code = cli.main(
        ["audit", "--no-discover", "--config", str(cfg), "--require-complete", "--fail-on", "never"]
    )
    capsys.readouterr()
    assert code == 1


def test_no_spawn_with_require_complete_is_usage_error(tmp_path):
    cfg = write_cfg(tmp_path, mk_servers(2))
    with pytest.raises(SystemExit) as exc:
        cli.main(["audit", "--no-discover", "--config", str(cfg), "--no-spawn", "--require-complete"])
    assert exc.value.code == 2


@pytest.mark.parametrize("value", ["-1", "-50"])
def test_max_soft_pairs_negative_is_usage_error(tmp_path, value):
    cfg = write_cfg(tmp_path, mk_servers(2))
    with pytest.raises(SystemExit) as exc:
        cli.main(["audit", "--no-discover", "--config", str(cfg), "--max-soft-pairs", value])
    assert exc.value.code == 2


def test_e13_e14_fail_on_and_min_score_keep_semantics(tmp_path, capsys, monkeypatch):
    servers = mk_servers(2)
    tools_by = {servers[0].name: [mk_tool("read_file")], servers[1].name: [mk_tool("read_file")]}
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)

    # AGT201 is an error -> --fail-on error exits 1; --fail-on never exits 0.
    assert cli.main(["audit", "--no-discover", "--config", str(cfg), "--fail-on", "error"]) == 1
    assert cli.main(["audit", "--no-discover", "--config", str(cfg), "--fail-on", "never"]) == 0
    # min-score independent of fail-on never, unchanged by stats.
    assert cli.main(["audit", "--no-discover", "--config", str(cfg), "--fail-on", "never", "--min-score", "95"]) == 1


def test_e15_multiple_report_formats_in_one_run(tmp_path, capsys, monkeypatch):
    servers = mk_servers(2)
    tools_by = {servers[0].name: [mk_tool("read_alpha")], servers[1].name: [mk_tool("read_alpha")]}
    patch_introspect(monkeypatch, tools_by)
    cfg = write_cfg(tmp_path, servers)
    jout = tmp_path / "out.json"
    sout = tmp_path / "out.sarif"

    code = cli.main(
        [
            "audit", "--no-discover", "--config", str(cfg),
            "--json-out", str(jout), "--sarif-out", str(sout), "--format", "text",
        ]
    )
    text = capsys.readouterr().out
    assert code == 1
    assert "conflict analysis: complete" in text
    jp = json.loads(jout.read_text(encoding="utf-8"))
    sp = json.loads(sout.read_text(encoding="utf-8"))
    assert jp["conflict_analysis"]["status"] == "complete"
    assert sp["runs"][0]["properties"]["conflictAnalysis"]["status"] == "complete"
