"""Round-2 P1-2: report conclusions must match coverage/analysis completeness."""

from __future__ import annotations

import json
from pathlib import Path

from agentcheckup import cli
from agentcheckup.conflicts import MAX_PER_GROUP
from agentcheckup.engine import lint_audit
from agentcheckup.models import ServerConfig, Tool
from agentcheckup.report import render_json, render_sarif, render_text


def tool(name: str, desc: str = "Read a document from the workspace and return its contents.") -> Tool:
    return Tool.from_raw({"name": name, "description": desc, "inputSchema": {"type": "object"}})


def servers(n: int) -> list[ServerConfig]:
    return [ServerConfig(name=f"s{i}", command="mock", args=["-n", str(i)]) for i in range(n)]


def assert_not_ship_it(text: str):
    assert "Ship it" not in text
    assert "Fully verified" not in text


# 1. Complete clean audit -> final grade and Ship it allowed.
def test_1_complete_clean_audit_may_say_ship_it():
    from agentcheckup.loader import load_from_file

    clean = load_from_file(Path(__file__).parent / "fixtures" / "good_tools.json")
    ss = servers(2)
    r = lint_audit(ss, {"s0": [clean[0]], "s1": [clean[1]]})
    assert r.findings == []
    t = render_text(r)
    assert "Grade A" in t and "No findings. Ship it." in t
    p = json.loads(render_json(r))
    assert p["analysis_complete"] is True and p["provisional"] is False


# 2. Zero of N servers verified.
def test_2_no_servers_verified_is_incomplete_provisional():
    ss = servers(1)
    r = lint_audit(ss, {}, soft_enabled=False)  # 0/1 verified + disabled -> used to say Ship it
    t = render_text(r)
    assert_not_ship_it(t)
    assert "provisional" in t.lower() and "INCOMPLETE" in t
    assert "limited coverage" in t.lower() or "0/1" in t
    p = json.loads(render_json(r))
    assert p["analysis_complete"] is False and p["provisional"] is True
    s = json.loads(render_sarif(r))
    assert s["runs"][0]["properties"]["analysisComplete"] is False
    # Unexecuted checks are not turned into error-severity config findings.
    assert not [f for f in r.findings if f.severity.value == "error"]


# 3. Partial server coverage.
def test_3_partial_server_coverage_not_ship_it():
    ss = servers(3)
    r = lint_audit(ss, {"s0": [tool("a_clean_name")], "s1": [tool("b_clean_name")]})
    assert r.servers_inspected == 2 and r.servers_unverified == 1
    t = render_text(r)
    assert_not_ship_it(t)
    assert "provisional" in t.lower() or "partial" in t.lower()


# 4. Partial tool lists despite 100% server response rate.
def test_4_partial_tool_lists_not_ship_it():
    ss = servers(2)
    r = lint_audit(
        ss,
        {"s0": [tool("read_alpha")], "s1": [tool("write_beta")]},
        partial={"s1": "stopped after 10 pages"},
    )
    assert r.servers_inspected == 2 and r.servers_partial == 1
    t = render_text(r)
    assert_not_ship_it(t)
    assert "partial" in t.lower()
    assert json.loads(render_json(r))["analysis_complete"] is False


# 5. Config load failure.
def test_5_config_load_failure_blocks_clean_pass():
    ss = servers(2)
    r = lint_audit(
        ss,
        {"s0": [tool("read_alpha")], "s1": [tool("write_beta")]},
        configs_requested=3,
        configs_loaded=2,
        configs_failed=1,
        config_diagnostics=[
            {"path": "bad.json", "label": "explicit", "status": "invalid_json", "ok": False, "server_count": 0, "detail": "invalid JSON"}
        ],
    )
    t = render_text(r)
    assert_not_ship_it(t)
    assert "bad.json" in t and "invalid_json" in t
    assert json.loads(render_json(r))["analysis_complete"] is False


# 6. Conflict analysis disabled (even when all servers inspected).
def test_6_conflict_analysis_disabled_not_ship_it():
    ss = servers(2)
    r = lint_audit(
        ss,
        {"s0": [tool("read_alpha")], "s1": [tool("write_beta")]},
        soft_enabled=False,
    )
    assert r.servers_inspected == 2 and r.conflict_analysis.status == "disabled"
    t = render_text(r)
    assert_not_ship_it(t)
    assert "disabled" in t and "provisional" in t.lower()


# 7a. Soft scoring budget exhausted.
def test_7a_scoring_budget_exhausted_not_ship_it():
    ss = servers(6)
    by = {s.name: [tool(f"read_doc_{s.name}_{k}") for k in range(10)] for s in ss}
    r = lint_audit(ss, by, max_soft_pairs=2)
    assert r.conflict_analysis.status == "partial"
    t = render_text(r)
    assert_not_ship_it(t)
    assert "scoring budget" in t.lower() or "comparison budget" in t.lower()
    assert "provisional" in t.lower()


# 7b. Work budget exhausted is distinguished from scoring budget.
def test_7b_work_budget_exhausted_distinguished_from_scoring_budget():
    # 100 tools with exact same name across 100 distinct servers: soft phase skips
    # every same-name pair (owned by phase 1), exhausting work budget at max_pairs=1.
    ss = servers(100)
    by = {s.name: [tool("read_file")] for s in ss}
    r = lint_audit(ss, by, max_soft_pairs=1)
    ca = r.conflict_analysis
    assert ca.soft_truncation_reason == "work_budget"
    assert ca.soft_candidate_visits <= ca.soft_work_budget
    t = render_text(r)
    assert "work budget" in t.lower()
    assert_not_ship_it(t)


# 8. Single server not_applicable: explicitly distinguished from full cross-server pass.
def test_8_single_server_not_applicable_explained_and_not_ship_it():
    ss = servers(1)
    r = lint_audit(ss, {"s0": [tool("read_alpha")]})
    assert r.conflict_analysis.status == "not_applicable"
    t = render_text(r)
    assert "not applicable" in t.lower()
    assert_not_ship_it(t)


# 9. Baseline filtered down to zero findings.
def test_9_baseline_filtered_clean_findings_does_not_say_ship_it(tmp_path, capsys, monkeypatch):
    # One warning-level config/tool finding so baseline suppresses something.
    bad_tool = Tool.from_raw({
        "name": "read file", "description": "Read a file.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
    })
    tools = {"s0": [bad_tool], "s1": [tool("write_beta")]}

    def fake_intro(server, timeout):
        return list(tools[server.key]), None, None

    monkeypatch.setattr(cli, "_introspect", fake_intro)
    cfg = tmp_path / "cfg.json"
    cfg.write_text(
        json.dumps({"mcpServers": {"s0": {"command": "mock", "args": ["0"]}, "s1": {"command": "mock", "args": ["1"]}}}),
        encoding="utf-8",
    )
    baseline = tmp_path / "b.json"
    assert cli.main([
        "audit", "--no-discover", "--config", str(cfg),
        "--write-baseline", str(baseline), "--fail-on", "never",
    ]) == 0
    capsys.readouterr()

    # Run once as JSON to collect exact findings for the baseline file.
    cli.main([
        "audit", "--no-discover", "--config", str(cfg),
        "--write-baseline", str(baseline), "--fail-on", "never", "--format", "json",
    ])
    first = json.loads(capsys.readouterr().out)

    fingerprints = []
    for f in first["findings"]:
        material = "|".join([f["rule"], f.get("tool", ""), f.get("where", ""), f["message"]])
        import hashlib

        fingerprints.append({"fingerprint": hashlib.sha256(material.encode()).hexdigest()[:16], "rule": f["rule"]})
    baseline.write_text(json.dumps({"version": 1, "findings": fingerprints}), encoding="utf-8")

    code = cli.main([
        "audit", "--no-discover", "--config", str(cfg), "--baseline", str(baseline),
        "--format", "json", "--fail-on", "never",
    ])
    p = json.loads(capsys.readouterr().out)
    assert code == 0
    assert p["findings"] == [] and p["suppressed"] == len(first["findings"]) > 0
    assert p["coverage"] == 1.0
    assert p["configs_failed"] == 0

    cli.main([
        "audit", "--no-discover", "--config", str(cfg), "--baseline", str(baseline),
        "--fail-on", "never",
    ])
    t = capsys.readouterr().out
    assert_not_ship_it(t)
    assert "baseline" in t.lower()


def test_group_output_truncation_blocks_ship_it():
    ss = servers(25)
    r = lint_audit(ss, {s.name: [tool("read_file")] for s in ss})
    assert r.conflict_analysis.group_output_truncated is True
    assert sum(1 for f in r.findings if f.rule == "AGT201") == MAX_PER_GROUP
    assert_not_ship_it(render_text(r))
