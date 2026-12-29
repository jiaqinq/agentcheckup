"""Token estimates use only the lists collected by this audit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentcheckup import ServerConfig, Tool, cli, lint_audit
from agentcheckup.loader import load_from_file
from agentcheckup.report import render_json, render_sarif, render_text
from agentcheckup.tokens import manifest_tokens


def tool(name: str, description: str = "Return a document from the workspace.") -> Tool:
    return Tool.from_raw(
        {"name": name, "description": description, "inputSchema": {"type": "object"}}
    )


def test_breakdown_is_opt_in_and_leaves_findings_and_totals_alone():
    servers = [ServerConfig(name="git"), ServerConfig(name="files")]
    tools = {"files": [tool("read_file")], "git": [tool("read_file")]}
    plain = lint_audit(servers, tools)
    detailed = lint_audit(servers, tools, token_breakdown=True)
    payload = json.loads(render_json(detailed))
    rows = payload.pop("token_breakdown")
    assert payload == json.loads(render_json(plain))
    assert [r["server"] for r in rows] == ["files", "git"]
    assert "manifest tokens by server" not in render_text(plain)
    assert "manifest_budget" not in payload
    run = json.loads(render_sarif(detailed))["runs"][0]
    assert run["properties"].pop("tokenBreakdown") == rows
    assert run == json.loads(render_sarif(plain))["runs"][0]


def test_instances_empty_partial_and_unverified_are_distinct():
    servers = [ServerConfig(name="fs", instance=f"fs#{i}") for i in range(1, 5)]
    tools = {"fs#2": [], "fs#3": [tool("x")], "fs#4": [tool("y", "读取文件" * 20)]}
    report = lint_audit(servers, tools, partial={"fs#4": "page cap"}, token_breakdown=True)
    rows = json.loads(render_json(report))["token_breakdown"]
    assert [r["server"] for r in rows] == ["fs#4", "fs#3", "fs#2", "fs#1"]
    assert rows[0]["status"] == "partial"
    assert rows[0]["estimated_tokens"] == manifest_tokens(tools["fs#4"])
    assert rows[1]["status"] == "complete"
    assert rows[2] == {
        "server": "fs#2",
        "status": "complete",
        "tool_count": 0,
        "estimated_tokens": 0,
    }
    assert rows[3] == {
        "server": "fs#1",
        "status": "unverified",
        "tool_count": None,
        "estimated_tokens": None,
    }
    text = render_text(report)
    assert "manifest tokens (partial)" in text
    assert "'fs#1': unknown [unverified]" in text
    assert "'fs#2': ~0 tokens, 0 tool(s) [complete]" in text


def test_over_budget_clean_manifest_does_not_recommend_shipping():
    first, second = load_from_file(Path(__file__).parent / "fixtures" / "good_tools.json")
    report = lint_audit(
        [ServerConfig(name="one", command="first"), ServerConfig(name="two", command="second")],
        {"one": [first], "two": [second]},
        max_manifest_tokens=0,
    )
    assert not report.findings and report.analysis_complete
    text = render_text(report)
    assert "manifest budget: exceeded" in text
    assert "Ship it" not in text
    assert "clean" not in text


def test_only_text_limits_rows_and_escapes_control_characters():
    servers = [ServerConfig(name=f"server-{n:02d}") for n in range(11)]
    servers.append(ServerConfig(name="url\nhttps://example.test/?apiKey=privateValue"))
    report = lint_audit(servers, {}, token_breakdown=True)
    assert "+2 more" in render_text(report)
    verbose = render_text(report, verbose=True)
    assert "url\\nhttps://" in verbose
    assert "privateValue" not in verbose + render_json(report) + render_sarif(report)
    assert len(json.loads(render_json(report))["token_breakdown"]) == 12


@pytest.fixture
def audit(tmp_path, monkeypatch):
    cfg = tmp_path / "servers.json"
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "files": {"command": "fake-files"},
                    "copy": {"command": "fake-files"},
                    "git": {"command": "fake-git"},
                }
            }
        ),
        encoding="utf-8",
    )
    calls = []
    tools = [tool("read_file")]

    def probe(server, timeout):
        calls.append(server.command)
        return tools, None, None

    monkeypatch.setattr(cli, "discover", lambda: pytest.fail("unexpected client discovery"))
    monkeypatch.setattr(cli, "_introspect", probe)
    args = ["audit", "--no-discover", "--config", str(cfg), "--probe", "--fail-on", "never"]
    return args, calls, tools


def test_cli_reuses_deduplicated_probes_and_respects_combined_limit(audit, tmp_path, capsys):
    args, calls, tools = audit
    total = manifest_tokens(tools * 2)
    report = tmp_path / "report.json"
    sarif = tmp_path / "report.sarif"
    assert (
        cli.main(
            [
                *args,
                "--token-breakdown",
                "--max-manifest-tokens",
                str(total),
                "--json-out",
                str(report),
                "--sarif-out",
                str(sarif),
            ]
        )
        == 0
    )
    assert sorted(calls) == ["fake-files", "fake-git"]
    text = capsys.readouterr().out
    assert "within_budget" in text
    assert "manifest tokens by server" in text
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["manifest_budget"] == {
        "limit": total,
        "estimated_tokens": total,
        "status": "within_budget",
    }
    assert len(data["token_breakdown"]) == 2
    props = json.loads(sarif.read_text(encoding="utf-8"))["runs"][0]["properties"]
    assert props["manifestBudget"] == data["manifest_budget"]
    assert props["tokenBreakdown"] == data["token_breakdown"]


def test_limit_failure_survives_baseline_suppression(audit, tmp_path, capsys):
    args, _, tools = audit
    baseline = str(tmp_path / "baseline.json")
    assert cli.main([*args, "--write-baseline", baseline]) == 0
    capsys.readouterr()
    limit = manifest_tokens(tools * 2) - 1
    assert (
        cli.main(
            [*args, "--baseline", baseline, "--format", "json", "--max-manifest-tokens", str(limit)]
        )
        == 1
    )
    out = capsys.readouterr()
    assert "--max-manifest-tokens" in out.err
    payload = json.loads(out.out)
    assert payload["manifest_budget"]["status"] == "exceeded"
    assert payload["findings"] == []
    assert payload["suppressed"] > 0


@pytest.mark.parametrize("problem", ["missing", "partial", "unverified"])
def test_incomplete_manifests_do_not_pass_the_budget(problem, audit, tmp_path, monkeypatch, capsys):
    args, _, tools = audit
    if problem == "missing":
        args.extend(["--config", str(tmp_path / "missing.json")])
    else:
        result = (tools, None, "page cap") if problem == "partial" else ([], "failed", None)
        monkeypatch.setattr(cli, "_introspect", lambda *a: result)
    assert cli.main([*args, "--format", "json", "--max-manifest-tokens", "999999"]) == 1
    out = capsys.readouterr()
    assert "incomplete" in out.err
    assert json.loads(out.out)["manifest_budget"]["status"] == "incomplete"


def test_conflict_budget_does_not_change_manifest_budget(audit, capsys):
    args, _, _ = audit
    assert (
        cli.main(
            [*args, "--max-manifest-tokens", "999999", "--max-soft-pairs", "0", "--format", "json"]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["analysis_complete"] is False
    assert payload["manifest_budget"]["status"] == "within_budget"


def test_real_empty_lists_pass_zero_limit(audit, monkeypatch, capsys):
    args, _, _ = audit
    monkeypatch.setattr(cli, "_introspect", lambda *a: ([], None, None))
    assert cli.main([*args, "--max-manifest-tokens", "0", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["estimated_tokens"] == 0


def test_no_spawn_only_reports_unknown(audit, capsys):
    args, calls, _ = audit
    assert cli.main([*args, "--no-spawn", "--token-breakdown"]) == 0
    text = capsys.readouterr().out
    assert calls == []
    assert "manifest unknown" in text
    assert text.count("unknown [unverified]") == 2


@pytest.mark.parametrize("extra", [["-1"], ["invalid"], ["0", "--no-spawn"], ["1", "--dry-run"]])
def test_invalid_budget_exits_before_probing(extra, audit):
    args, calls, _ = audit
    with pytest.raises(SystemExit) as exc:
        cli.main([*args, "--max-manifest-tokens", *extra])
    assert exc.value.code == 2
    assert calls == []


@pytest.mark.parametrize("invalid", [True, -1, 1.5])
def test_invalid_api_limit_is_rejected(invalid):
    with pytest.raises(ValueError, match="max_manifest_tokens"):
        lint_audit([], {}, max_manifest_tokens=invalid)
