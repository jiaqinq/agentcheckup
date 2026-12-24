"""Round-3 P0-2: structurally invalid JSON/TOML config content must be diagnosed.

Covers reviewer cases A-W: invalid server blocks/entries/field types, legal empty
configs, mixed valid+invalid declarations, nested shapes, TOML, strict/non-strict
exit codes, --no-spawn, --dry-run, JSON/SARIF/text output, baseline and repeated
runs in one process. All configs are synthetic temp files; no real configs are
read, no real processes are started (introspection is monkeypatched).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agentcheckup import cli, discovery
from agentcheckup.discovery import ConfigLocation
from agentcheckup.models import Tool

HAS_TOMLLIB = sys.version_info >= (3, 11)


def write_raw(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_json(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def mk_tool(name: str = "read_file") -> Tool:
    return Tool.from_raw({
        "name": name,
        "description": "Read a UTF-8 text file from the sandbox and return its contents as a string.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    })


def diag_of(tmp_path: Path, payload, **kwargs) -> discovery.ConfigLoadResult:
    p = write_json(tmp_path / "cfg.json", payload)
    return discovery.load_config(p, "Cursor", client="Cursor", scope="user", **kwargs)


# --------------------------------------------------------------------------- #
# A-I: malformed block / entry / field types (direct loader)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "payload",
    [
        {"mcpServers": []},            # A array
        {"mcpServers": "oops"},        # B string
        {"mcpServers": None},          # C explicit null
    ],
)
def test_a_b_c_invalid_server_block(tmp_path, payload):
    r = diag_of(tmp_path, payload)
    assert r.servers == []
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == "invalid_server_block"
    assert "mcpServers" in r.diagnostic.detail
    assert "oops" not in r.diagnostic.detail


@pytest.mark.parametrize(
    "entry",
    [
        "oops-string",              # D string entry
        ["not", "an", "object"],    # E array entry
        None,
        "still-string",
    ],
)
def test_d_e_invalid_server_entry(tmp_path, entry):
    r = diag_of(tmp_path, {"mcpServers": {"bad": entry}})
    assert r.servers == []
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == "invalid_server_entry"
    assert "bad" in r.diagnostic.detail
    assert "oops-string" not in r.diagnostic.detail
    assert "still-string" not in r.diagnostic.detail


@pytest.mark.parametrize(
    ("field", "value", "expected_type"),
    [
        ("command", ["oops"], "list"),                  # F
        ("command", {"exe": "oops"}, "dict"),           # G
        ("url", {"test": 1}, "dict"),                   # H
        ("serverUrl", ["https://example.invalid"], "list"),  # I
    ],
)
def test_f_g_h_i_invalid_command_and_url_types(tmp_path, field, value, expected_type):
    r = diag_of(tmp_path, {"mcpServers": {"bad": {field: value}}})
    assert r.servers == []
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == "invalid_field_type"
    detail = r.diagnostic.detail
    assert "bad" in detail and field in detail
    assert "string" in detail.lower() and expected_type in detail.lower()
    assert "oops" not in detail and "example.invalid" not in detail


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("args", "not-a-list"),
        ("args", [{"x": 1}]),
        ("args", [123]),
        ("env", ["not", "an", "object"]),
        ("env", {"KEY": ["list-value"]}),
        ("env", {"KEY": {"nested": 1}}),
        ("headers", {"Authorization": ["Bearer x"]}),
        ("headers", {"Authorization": {"token": "x"}}),
        ("headers", "Bearer x"),
        ("env_vars", "GITHUB_TOKEN"),
        ("env_vars", [{"name": "X"}]),
        ("cwd", ["/tmp"]),
        ("cwd", {"path": "/tmp"}),
        ("type", ["http"]),
        ("transport", {"kind": "http"}),
        ("startup_timeout_sec", "10"),
        ("startup_timeout_sec", {"seconds": 10}),
    ],
)
def test_other_supported_fields_reject_wrong_types(tmp_path, field, value):
    r = diag_of(tmp_path, {"mcpServers": {"bad": {"command": "mock", field: value}}})
    assert r.servers == []
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == "invalid_field_type"
    assert field in r.diagnostic.detail
    # No raw value leakage.
    for raw in ("not-a-list", "not-an-object", "Bearer x", "GITHUB_TOKEN", "/tmp", "seconds"):
        assert raw not in r.diagnostic.detail


def test_scalar_env_and_headers_values_remain_accepted(tmp_path):
    r = diag_of(
        tmp_path,
        {
            "mcpServers": {
                "ok": {
                    "command": "mock",
                    "env": {"PORT": 3000, "DEBUG": True},
                    "headers": {"X-Retry": 3},
                    "env_vars": ["HOME"],
                    "cwd": "/tmp/work",
                    "startup_timeout_sec": 12.5,
                    "type": "http",
                }
            }
        },
    )
    assert r.diagnostic.ok is True and r.diagnostic.status == "ok"
    assert len(r.servers) == 1
    s = r.servers[0]
    assert s.env == {"PORT": "3000", "DEBUG": "True"}
    assert s.headers == {"X-Retry": "3"}
    assert s.cwd == "/tmp/work"
    assert s.startup_timeout == 12.5


# --------------------------------------------------------------------------- #
# J-K: legal empty configs are NOT errors
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("payload", [{}, {"mcpServers": {}}, {"theme": "dark", "page": 1}])
def test_j_k_legal_empty_and_unrelated_config_are_empty_not_failed(tmp_path, payload):
    r = diag_of(tmp_path, payload)
    assert r.servers == []
    assert r.diagnostic.ok is True
    assert r.diagnostic.status == "empty"


# --------------------------------------------------------------------------- #
# L: mixed valid and invalid declarations in one file
# --------------------------------------------------------------------------- #


def test_l_mixed_valid_and_invalid_server_keeps_valid_one(tmp_path):
    payload = {
        "mcpServers": {
            "good": {"command": "mock-good"},
            "bad": {"command": ["oops"]},
        }
    }
    r = diag_of(tmp_path, payload)
    assert [s.name for s in r.servers] == ["good"]
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == "invalid_field_type"
    assert r.diagnostic.server_count == 1
    assert "bad" in r.diagnostic.detail and "command" in r.diagnostic.detail


def test_l_mixed_entry_types_keeps_valid_one(tmp_path):
    payload = {"mcpServers": {"good": {"command": "mock-good"}, "bad": "oops"}}
    r = diag_of(tmp_path, payload)
    assert [s.name for s in r.servers] == ["good"]
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == "invalid_server_entry"


def test_load_servers_compat_returns_valid_only_and_never_raises(tmp_path):
    p = write_json(
        tmp_path / "mixed.json",
        {"mcpServers": {"good": {"command": "mock-good"}, "bad": {"command": ["x"]}}},
    )
    assert [s.name for s in discovery.load_servers(p)] == ["good"]
    for bad_payload in (
        {"mcpServers": []},
        {"mcpServers": {"bad": "oops"}},
        {"mcpServers": {"bad": {"command": ["oops"]}}},
        {"mcpServers": {"bad": {"url": {"test": 1}}}},
    ):
        q = write_json(tmp_path / "bad.json", bad_payload)
        assert discovery.load_servers(q) == []


# --------------------------------------------------------------------------- #
# O: nested structures and non-matching project entries
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"mcp": {"servers": []}}, "invalid_server_block"),
        ({"mcp": {"mcpServers": {"bad": "oops"}}}, "invalid_server_entry"),
        ({"mcp": {"servers": {"bad": {"url": ["x"]}}}}, "invalid_field_type"),
        ({"servers": {"bad": {"command": ["x"]}}}, "invalid_field_type"),
        ({"mcp_servers": "oops"}, "invalid_server_block"),
        ({"context_servers": []}, "invalid_server_block"),
    ],
)
def test_o_nested_and_alternate_block_shapes(tmp_path, payload, status):
    r = diag_of(tmp_path, payload)
    assert r.diagnostic.ok is False
    assert r.diagnostic.status == status


def test_o_project_entry_validated_only_for_matching_cwd(tmp_path):
    here = tmp_path / "project"
    here.mkdir()
    other = str(tmp_path / "other-project")
    payload = {
        "projects": {
            other: {"mcpServers": []},  # not our cwd -> ignored, not an error
            str(here): {"mcpServers": {"bad": {"command": ["x"]}}},
        }
    }
    r_here = diag_of(tmp_path, payload, cwd=here)
    assert r_here.diagnostic.ok is False
    assert r_here.diagnostic.status == "invalid_field_type"
    assert r_here.diagnostic.server_count == 0

    # Running from a different cwd must not report the unrelated project's error.
    r_other = diag_of(tmp_path, payload, cwd=tmp_path / "nowhere")
    assert r_other.diagnostic.ok is True
    assert r_other.diagnostic.status == "empty"


def test_unrelated_top_level_keys_are_never_flagged(tmp_path):
    payload = {
        "editor.fontSize": 14,
        "files.exclude": {"**/.git": True},
        "theme": "dark",
        "mcpServers": {"ok": {"command": "mock"}},
    }
    r = diag_of(tmp_path, payload)
    assert r.diagnostic.ok is True and r.diagnostic.status == "ok"


# --------------------------------------------------------------------------- #
# P: TOML structural errors (only where tomllib exists; 3.10 -> unavailable)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected_when_tomllib"),
    [
        ('mcp_servers = "oops"\n', "invalid_server_block"),
        ('[mcp_servers]\nbad = "oops"\n', "invalid_server_entry"),
        ('[mcp_servers.bad]\ncommand = ["oops"]\n', "invalid_field_type"),
    ],
)
def test_p_toml_structure_validation(tmp_path, text, expected_when_tomllib):
    p = write_raw(tmp_path / "cfg.toml", text)
    r = discovery.load_config(p, "Codex CLI", client="Codex CLI", scope="user")
    if HAS_TOMLLIB:
        assert r.diagnostic.ok is False
        assert r.diagnostic.status == expected_when_tomllib
        assert r.servers == []
    else:
        assert r.diagnostic.ok is False
        assert r.diagnostic.status == "tomllib_unavailable"


# --------------------------------------------------------------------------- #
# CLI end-to-end: M, N, Q, R, S, T, U, V, W
# --------------------------------------------------------------------------- #


def run_audit(monkeypatch, capsys, locations, argv, introspect_calls=None):
    calls = introspect_calls if introspect_calls is not None else []
    monkeypatch.setattr(cli, "discover", lambda cwd=None: list(locations))

    def fake_intro(server, timeout):
        calls.append(server.name)
        return [mk_tool(f"tool_from_{server.name}")], None, None

    monkeypatch.setattr(cli, "_introspect", fake_intro)
    code = cli.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err, calls


def test_q_r_m_normal_and_invalid_configs_together(tmp_path, monkeypatch, capsys):
    good = write_json(tmp_path / "good.json", {"mcpServers": {"good": {"command": "mock-good"}}})
    mixed = write_json(
        tmp_path / "mixed.json",
        {
            "mcpServers": {
                "good2": {"command": "mock-good2"},
                "bad": {"command": ["oops"]},
            }
        },
    )
    locs = [
        ConfigLocation("Cursor", good, "Cursor", "user"),
        ConfigLocation("Cursor", mixed, "Cursor", "user"),
    ]
    base = ["audit", "--no-discover", "--probe", "--format", "json", "--fail-on", "never"]
    code, out, err, calls = run_audit(
        monkeypatch, capsys, locs,
        [*base, "--config", str(good), "--config", str(mixed), "--require-complete"],
    )
    assert code == 1  # Q: strict fails even with --fail-on never
    p = json.loads(out)
    assert p["configs_requested"] == 2
    assert p["configs_loaded"] == 1
    assert p["configs_failed"] == 1
    assert p["analysis_complete"] is False
    assert p["server_count"] == 2  # good from both files still checked (R)
    assert sorted(calls) == ["good", "good2"]  # invalid declaration never started
    assert "oops" not in out + err  # no raw field value leaked
    bad_diag = [d for d in p["config_diagnostics"] if not d["ok"]][0]
    assert bad_diag["status"] == "invalid_field_type"
    assert "bad" in bad_diag["detail"] and "command" in bad_diag["detail"]

    # Non-strict, --fail-on never: exit 0, still audits valid servers, marks incomplete.
    calls.clear()
    code2, out2, _, calls2 = run_audit(
        monkeypatch, capsys, locs,
        [*base, "--config", str(good), "--config", str(mixed)],
    )
    assert code2 == 0
    p2 = json.loads(out2)
    assert p2["configs_failed"] == 1 and p2["analysis_complete"] is False
    assert sorted(calls2) == ["good", "good2"]


def test_n_all_declarations_invalid_strict_nonzero(tmp_path, monkeypatch, capsys):
    bad = write_json(tmp_path / "bad.json", {"mcpServers": {"a": "oops", "b": {"url": {"x": 1}}}})
    loc = ConfigLocation("Cursor", bad, "Cursor", "user")
    code, out, err, calls = run_audit(
        monkeypatch, capsys, [loc],
        ["audit", "--no-discover", "--probe", "--config", str(bad),
         "--require-complete", "--fail-on", "never", "--format", "json"],
    )
    assert code == 1
    p = json.loads(out)
    assert p["configs_failed"] == 1 and p["server_count"] == 0
    assert p["analysis_complete"] is False
    assert calls == []


def test_s_no_spawn_reports_invalid_structure_without_starting(tmp_path, monkeypatch, capsys):
    cfg = write_json(tmp_path / "bad.json", {"mcpServers": {"bad": {"command": ["oops"]}}})
    loc = ConfigLocation("Cursor", cfg, "Cursor", "user")
    code, out, _, calls = run_audit(
        monkeypatch, capsys, [loc],
        ["audit", "--no-discover", "--config", str(cfg), "--no-spawn",
         "--fail-on", "never", "--format", "json"],
    )
    assert code == 0 and calls == []
    p = json.loads(out)
    assert p["configs_failed"] == 1 and p["analysis_complete"] is False


def test_t_dry_run_reports_invalid_structure_without_starting(tmp_path, monkeypatch, capsys):
    cfg = write_json(
        tmp_path / "bad.json",
        {"mcpServers": {"bad": {"command": ["oops"]}, "good": {"command": "mock-good"}}},
    )
    loc = ConfigLocation("Cursor", cfg, "Cursor", "user")
    code, out, err, calls = run_audit(
        monkeypatch, capsys, [loc],
        ["audit", "--no-discover", "--config", str(cfg), "--dry-run"],
    )
    assert code == 0 and calls == []
    assert "good" in out and "Nothing was executed" in out
    assert "invalid_field_type" in err or "invalid_field_type" in out
    assert "oops" not in out + err


def test_u_text_json_sarif_outputs_for_invalid_structure(tmp_path, monkeypatch, capsys):
    cfg = write_json(tmp_path / "bad.json", {"mcpServers": {"bad": {"url": {"test": 1}}}})
    loc = ConfigLocation("Cursor", cfg, "Cursor", "user")
    base = ["audit", "--no-discover", "--probe", "--config", str(cfg), "--fail-on", "never"]

    code, out, _, _ = run_audit(monkeypatch, capsys, [loc], [*base, "--format", "text"])
    assert code == 0
    assert "Ship it" not in out
    assert "INCOMPLETE" in out
    assert "invalid_field_type" in out
    assert "{'test'" not in out and '"test"' not in out  # raw value not rendered

    code, out, _, _ = run_audit(monkeypatch, capsys, [loc], [*base, "--format", "json"])
    j = json.loads(out)
    assert j["analysis_complete"] is False and j["configs_failed"] == 1

    code, out, _, _ = run_audit(monkeypatch, capsys, [loc], [*base, "--format", "sarif"])
    s = json.loads(out)
    props = s["runs"][0]["properties"]
    assert props["analysisComplete"] is False and props["configsFailed"] == 1
    assert props["configDiagnostics"][0]["status"] == "invalid_field_type"


def test_v_baseline_does_not_hide_invalid_structure(tmp_path, monkeypatch, capsys):
    good = write_json(tmp_path / "good.json", {"mcpServers": {"good": {"command": "mock-good"}}})
    bad = write_json(tmp_path / "bad.json", {"mcpServers": {"bad": {"command": ["oops"]}}})
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"version": 1, "findings": []}), encoding="utf-8")
    locs = [
        ConfigLocation("Cursor", good, "Cursor", "user"),
        ConfigLocation("Cursor", bad, "Cursor", "user"),
    ]
    code, out, _, _ = run_audit(
        monkeypatch, capsys, locs,
        ["audit", "--no-discover", "--probe", "--config", str(good), "--config", str(bad),
         "--baseline", str(baseline), "--require-complete", "--fail-on", "never", "--format", "json"],
    )
    assert code == 1
    p = json.loads(out)
    assert p["configs_failed"] == 1 and p["analysis_complete"] is False


def test_w_two_consecutive_audits_do_not_leak_structure_errors(tmp_path, monkeypatch, capsys):
    good = write_json(tmp_path / "good.json", {"mcpServers": {"good": {"command": "mock-good"}}})
    bad = write_json(tmp_path / "bad.json", {"mcpServers": {"bad": {"command": ["oops"]}}})
    monkeypatch.setattr(cli, "_introspect", lambda s, t: ([mk_tool()], None, None))
    monkeypatch.setattr(cli, "discover", lambda cwd=None: [])
    assert cli.main([
        "audit", "--no-discover", "--config", str(bad),
        "--require-complete", "--fail-on", "never", "--format", "json",
    ]) == 1
    p1 = json.loads(capsys.readouterr().out)
    assert p1["configs_failed"] == 1
    assert cli.main([
        "audit", "--no-discover", "--config", str(good), "--probe",
        "--require-complete", "--format", "json",
    ]) == 0
    p2 = json.loads(capsys.readouterr().out)
    assert p2["configs_failed"] == 0 and p2["analysis_complete"] is True
    assert all(d["ok"] for d in p2["config_diagnostics"])
