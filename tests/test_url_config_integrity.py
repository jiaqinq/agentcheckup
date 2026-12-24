"""Round-2 P0-1 (URL display redaction) and P0-2 (config load integrity).

All configs are synthetic files in tmp_path; introspection and HTTP sessions are
mocked or forbidden, so no real server is started and no real config is read.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from agentcheckup import cli, discovery
from agentcheckup.http import HttpSession, redact_url
from agentcheckup.loader import LoadError
from agentcheckup.models import Tool
from agentcheckup.report import render_json, render_sarif

#: Python 3.10 has no stdlib tomllib; discovery reports tomllib_unavailable
#: there instead of invalid_toml. Assert the one status that is correct for the
#: running interpreter (never a loose `in (...)` disjunction).
EXPECTED_BROKEN_TOML_STATUS = (
    "invalid_toml" if sys.version_info >= (3, 11) else "tomllib_unavailable"
)


def write_json(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def mk_tool(name: str = "read_file") -> Tool:
    return Tool.from_raw({"name": name, "description": "Read a file.", "inputSchema": {}})


# --------------------------------------------------------------------------- #
# P0-1 URL redaction
# --------------------------------------------------------------------------- #

URL_CASES = [
    "https://example.invalid/mcp?token=URLMARK_ONE",
    "https://example.invalid/mcp?api_key=URLMARK_TWO",
    "https://example.invalid/mcp?access_token=URLMARK_THREE",
    "https://example.invalid/mcp?password=URLMARK_FOUR",
    "https://user:URLMARK_FIVE@example.invalid/mcp",
    "https://URLMARK_SIX@example.invalid/mcp",
    "https://example.invalid/mcp#access_token=URLMARK_SEVEN",
    "https://example.invalid/mcp#token=URLMARK_EIGHT&x=1",
    "https://example.invalid/mcp?token=URLMARK_NINE_A&token=URLMARK_NINE_B",
    "https://example.invalid/mcp?ToKeN=URLMARK_TEN",
    "https://example.invalid/mcp?API_KEY=URLMARK_ELEVEN",
    "https://example.invalid/mcp?access%5Ftoken=URLMARK_TWELVE",
    "https://example.invalid/mcp?%74%6f%6b%65%6e=URLMARK_THIRTEEN",
    "https://example.invalid/mcp?token=URLMARK_FOURTEEN%26x%3D1",
    "http://[invalid-bracket?token=URLMARK_FIFTEEN",
    "not-a-valid-url?token=URLMARK_SIXTEEN",
    "https://example.invalid/mcp?secret=URLMARK_SEVENTEEN",
    "https://example.invalid/mcp?client_secret=URLMARK_EIGHTEEN",
]

ALL_MARKERS = [
    "URLMARK_ONE", "URLMARK_TWO", "URLMARK_THREE", "URLMARK_FOUR", "URLMARK_FIVE",
    "URLMARK_SIX", "URLMARK_SEVEN", "URLMARK_EIGHT", "URLMARK_NINE_A", "URLMARK_NINE_B",
    "URLMARK_TEN", "URLMARK_ELEVEN", "URLMARK_TWELVE", "URLMARK_THIRTEEN",
    "URLMARK_FOURTEEN", "URLMARK_FIFTEEN", "URLMARK_SIXTEEN", "URLMARK_SEVENTEEN",
    "URLMARK_EIGHTEEN",
]


@pytest.mark.parametrize("url", URL_CASES)
def test_dry_run_never_leaks_url_credentials(url, tmp_path, capsys, monkeypatch):
    cfg = write_json(tmp_path / "url.json", {"mcpServers": {"remote": {"url": url}}})

    def forbidden(*args, **kwargs):
        raise AssertionError("dry-run attempted network/process work")

    monkeypatch.setattr(cli, "_introspect", forbidden)
    monkeypatch.setattr(cli, "StdioSession", forbidden)
    monkeypatch.setattr(cli, "HttpSession", forbidden)

    code = cli.main(["audit", "--no-discover", "--config", str(cfg), "--dry-run"])
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 0
    for marker in ALL_MARKERS:
        assert marker not in combined
    assert "Nothing was executed" in combined


@pytest.mark.parametrize("url", URL_CASES)
def test_redact_url_unit_masks_every_marker(url):
    shown = redact_url(url)
    for marker in ALL_MARKERS:
        assert marker not in shown, (url, shown)


def test_dry_run_redacts_url_passed_in_command_args(tmp_path, capsys):
    url = "https://example.invalid/mcp?token=ARG_URL_MARKER"
    cfg = write_json(
        tmp_path / "c.json",
        {"mcpServers": {"s": {"command": "mock", "args": ["--endpoint", url]}}},
    )
    assert cli.main(["audit", "--no-discover", "--config", str(cfg), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "ARG_URL_MARKER" not in out


def test_internal_url_is_not_modified_by_display_redaction(tmp_path, monkeypatch):
    raw = "https://example.invalid/mcp?token=INTERNAL_KEEP_MARKER"
    session = HttpSession(raw)
    assert session.url == raw  # real transport still receives the full URL

    cfg = write_json(tmp_path / "c.json", {"mcpServers": {"remote": {"url": raw}}})
    seen_urls: list[str] = []

    def fake_intro(server, timeout):
        seen_urls.append(server.url)
        return [mk_tool("read_file")], None, None

    monkeypatch.setattr(cli, "_introspect", fake_intro)
    code = cli.main(["audit", "--no-discover", "--config", str(cfg), "--fail-on", "never"])
    assert code == 0
    assert seen_urls == [raw]


def test_all_audit_outputs_and_baseline_are_free_of_url_markers(tmp_path, capsys, monkeypatch):
    url = "https://example.invalid/mcp?token=FAILURE_REASON_MARKER&view=full"
    cfg = write_json(
        tmp_path / "c.json",
        {"mcpServers": {"remote": {"url": url, "headers": {"Authorization": "Bearer HDR_SECRET_MARKER"}}}},
    )

    def leaky_failure(server, timeout):
        # Simulate an upstream/library error string that embeds the raw URL.
        return [], f"connection failed for {server.url} with Authorization Bearer HDR_SECRET_MARKER", None

    monkeypatch.setattr(cli, "_introspect", leaky_failure)
    baseline = tmp_path / "baseline.json"
    jout = tmp_path / "report.json"
    sout = tmp_path / "report.sarif"

    for fmt in ("text", "json", "sarif"):
        assert cli.main([
            "audit", "--no-discover", "--config", str(cfg), "--probe",
            "--format", fmt, "--verbose", "--fail-on", "never",
            "--write-baseline", str(baseline), "--json-out", str(jout), "--sarif-out", str(sout),
        ]) == 0
        captured = capsys.readouterr()
        blobs = [captured.out, captured.err]
        for p in (baseline, jout, sout):
            if p.exists():
                blobs.append(p.read_text(encoding="utf-8"))
        for blob in blobs:
            assert "FAILURE_REASON_MARKER" not in blob
            assert "HDR_SECRET_MARKER" not in blob
        # Non-sensitive info is still useful: the server name and failure exist.
        assert "remote" in captured.out
        assert json.loads(jout.read_text(encoding="utf-8"))["server_count"] == 1
        assert json.loads(sout.read_text(encoding="utf-8"))["version"] == "2.1.0"

    # Read baseline path too.
    assert cli.main([
        "audit", "--no-discover", "--config", str(cfg), "--probe",
        "--baseline", str(baseline), "--fail-on", "never",
    ]) == 0
    captured = capsys.readouterr()
    assert "FAILURE_REASON_MARKER" not in captured.out + captured.err


def test_scan_url_failure_and_cmd_source_redact_url(capsys, monkeypatch):
    raw = "https://example.invalid/mcp?token=SCAN_URL_MARKER"

    class BrokenSession:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def list_tools(self):
            raise LoadError(f"upstream failure reaching {raw}")

    monkeypatch.setattr(cli, "HttpSession", BrokenSession)
    assert cli.main(["scan", "--url", raw, "--fail-on", "never"]) == 2
    err = capsys.readouterr().err
    assert "SCAN_URL_MARKER" not in err
    assert "example.invalid" in err  # non-sensitive URL structure kept


# --------------------------------------------------------------------------- #
# P0-2 configuration load diagnostics
# --------------------------------------------------------------------------- #


def test_load_config_status_taxonomy(tmp_path, monkeypatch):
    ok_cfg = write_json(tmp_path / "ok.json", {"mcpServers": {"a": {"command": "mock"}}})
    empty_cfg = write_json(tmp_path / "empty.json", {})
    empty_block = write_json(tmp_path / "empty_block.json", {"mcpServers": {}})
    bad_json = tmp_path / "bad.json"
    bad_json.write_text('{"SECRET_CONTENT_TOKEN": ', encoding="utf-8")
    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text("[mcp_servers\nSECRET_TOML_TOKEN", encoding="utf-8")
    non_utf8 = tmp_path / "latin.json"
    non_utf8.write_bytes(b'{"mcpServers": {"a": {"command": "\xff\xfe"}}}')
    root_list = write_json(tmp_path / "list.json", [1, 2, 3])
    root_str = write_json(tmp_path / "str.json", "hello")
    toml_cfg = tmp_path / "ok.toml"
    toml_cfg.write_text('[mcp_servers.a]\ncommand = "mock"\n', encoding="utf-8")

    r = discovery.load_config(ok_cfg, "Cursor", client="Cursor", scope="user")
    assert r.diagnostic.status == "ok" and r.diagnostic.ok and len(r.servers) == 1
    for p in (empty_cfg, empty_block):
        r = discovery.load_config(p)
        assert r.diagnostic.status == "empty" and r.diagnostic.ok and r.servers == []

    r = discovery.load_config(tmp_path / "does-not-exist.json")
    assert r.diagnostic.status == "not_found" and not r.diagnostic.ok

    r = discovery.load_config(bad_json)
    assert r.diagnostic.status == "invalid_json" and not r.diagnostic.ok
    assert "SECRET_CONTENT_TOKEN" not in r.diagnostic.detail

    r = discovery.load_config(bad_toml)
    assert r.diagnostic.status == EXPECTED_BROKEN_TOML_STATUS and not r.diagnostic.ok
    assert "SECRET_TOML_TOKEN" not in r.diagnostic.detail

    r = discovery.load_config(non_utf8)
    assert r.diagnostic.status == "encoding_error" and not r.diagnostic.ok

    for p in (root_list, root_str):
        r = discovery.load_config(p)
        assert r.diagnostic.status == "invalid_root" and not r.diagnostic.ok

    # PermissionError simulated deterministically (works on Windows and POSIX).
    denied = write_json(tmp_path / "denied.json", {"mcpServers": {}})
    real_read_bytes = Path.read_bytes

    def fake_read_bytes(self):
        if self == denied:
            raise PermissionError("simulated permission denial SECRET_EXC_TOKEN")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)
    r = discovery.load_config(denied)
    assert r.diagnostic.status == "permission_denied" and not r.diagnostic.ok
    assert "SECRET_EXC_TOKEN" not in r.diagnostic.detail
    monkeypatch.undo()

    # Missing optional tomllib on Python 3.10.
    monkeypatch.setitem(__import__("sys").modules, "tomllib", None)
    r = discovery.load_config(toml_cfg)
    assert r.diagnostic.status == "tomllib_unavailable" and not r.diagnostic.ok


def test_load_servers_public_compatibility_preserved(tmp_path):
    ok_cfg = write_json(tmp_path / "ok.json", {"mcpServers": {"a": {"command": "mock"}}})
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert [s.name for s in discovery.load_servers(ok_cfg)] == ["a"]
    assert discovery.load_servers(bad) == []
    assert discovery.load_servers(tmp_path / "missing.json") == []


def run_audit_cli(monkeypatch, capsys, locations, extra_args, introspect_map=None, failures=None):
    introspect_map = introspect_map or {}
    failures = failures or {}
    monkeypatch.setattr(cli, "discover", lambda cwd=None: list(locations))

    def fake_intro(server, timeout):
        if server.name in failures:
            return [], failures[server.name], None
        return list(introspect_map.get(server.name, [mk_tool(f"tool_{server.name}")] )), None, None

    monkeypatch.setattr(cli, "_introspect", fake_intro)
    code = cli.main(extra_args)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def json_args(*extra):
    return ["audit", "--format", "json", "--fail-on", "never", *extra]


def test_a_good_json_plus_broken_json_strict_and_normal(tmp_path, monkeypatch, capsys):
    good = write_json(tmp_path / "a.json", {"mcpServers": {"m": {"command": "mock-a"}}})
    bad = tmp_path / "b.json"
    bad.write_text("{", encoding="utf-8")

    # Repro command: normal config + broken JSON + --probe --require-complete --fail-on never.
    argv = [
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
        "--probe", "--require-complete", "--fail-on", "never",
    ]
    monkeypatch.setattr(
        cli, "_introspect", lambda server, timeout: ([mk_tool("read_file")], None, None)
    )
    assert cli.main(argv) == 1
    text = capsys.readouterr().out
    assert "Ship it" not in text

    # Structured JSON mode reports both server coverage and config completeness.
    cli.main([*argv, "--format", "json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["configs_requested"] == 2
    assert payload["configs_loaded"] == 1
    assert payload["configs_failed"] == 1
    assert len(payload["config_diagnostics"]) == 2
    assert payload["servers_inspected"] == 1 and payload["server_count"] == 1
    assert payload["coverage"] == 1.0  # server coverage semantics unchanged
    assert payload["analysis_complete"] is False
    failed = [d for d in payload["config_diagnostics"] if not d["ok"]]
    assert len(failed) == 1 and failed[0]["status"] == "invalid_json"

    # Normal (non-strict) mode still checks the good config and exits 0 on fail-on never,
    # but does not describe the run as fully complete.
    cli.main([
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
        "--fail-on", "never", "--format", "json",
    ])
    p2 = json.loads(capsys.readouterr().out)
    assert p2["server_count"] == 1 and p2["configs_failed"] == 1
    assert p2["analysis_complete"] is False

    # Normal mode default fail-on (error) treats config read failure as non-zero.
    assert cli.main([
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
    ]) == 1


def test_b_good_json_plus_broken_toml(tmp_path, capsys):
    good = write_json(tmp_path / "a.json", {"mcpServers": {"m": {"command": "mock-a"}}})
    bad = tmp_path / "b.toml"
    bad.write_text("[mcp_servers\nBROKEN_TOML_SECRET", encoding="utf-8")
    argv = [
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
        "--probe", "--require-complete", "--fail-on", "never", "--format", "json",
    ]
    monkeypatch = __import__("pytest").MonkeyPatch()
    try:
        monkeypatch.setattr(cli, "_introspect", lambda s, t: ([mk_tool()], None, None))
        assert cli.main(argv) == 1
        cap = capsys.readouterr()
    finally:
        monkeypatch.undo()
    payload = json.loads(cap.out)
    assert payload["configs_failed"] == 1 and payload["configs_loaded"] == 1
    assert "BROKEN_TOML_SECRET" not in cap.out + cap.err
    failed = [d for d in payload["config_diagnostics"] if not d["ok"]][0]
    assert failed["status"] == EXPECTED_BROKEN_TOML_STATUS


def test_c_all_configs_broken(tmp_path, capsys):
    b1 = tmp_path / "1.json"
    b1.write_text("{", encoding="utf-8")
    b2 = tmp_path / "2.json"
    b2.write_text("[1, 2]", encoding="utf-8")

    # Strict: exit 1 (EXIT_FINDINGS), still emits structured report.
    code = cli.main([
        "audit", "--no-discover", "--config", str(b1), "--config", str(b2),
        "--require-complete", "--fail-on", "never", "--format", "json",
    ])
    cap = capsys.readouterr()
    assert code == 1
    p = json.loads(cap.out)
    assert p["configs_requested"] == 2 and p["configs_loaded"] == 0 and p["configs_failed"] == 2
    assert p["analysis_complete"] is False

    # Non-strict with fail-on never: exit 0, but report explicitly marks incomplete.
    assert cli.main([
        "audit", "--no-discover", "--config", str(b1), "--config", str(b2),
        "--fail-on", "never", "--format", "text",
    ]) == 0
    t = capsys.readouterr().out
    assert "Ship it" not in t and "INCOMPLETE" in t


def test_d_legal_empty_config_is_loaded_not_failed(tmp_path, monkeypatch, capsys):
    empty = write_json(tmp_path / "empty.json", {"mcpServers": {}})
    normal = write_json(tmp_path / "ok.json", {"mcpServers": {"m": {"command": "mock-a"}}})
    monkeypatch.setattr(cli, "_introspect", lambda s, t: ([mk_tool()], None, None))
    code = cli.main([
        "audit", "--no-discover", "--config", str(empty), "--config", str(normal),
        "--probe", "--require-complete", "--fail-on", "never", "--format", "json",
    ])
    p = json.loads(capsys.readouterr().out)
    assert code == 0
    assert p["configs_requested"] == 2 and p["configs_loaded"] == 2 and p["configs_failed"] == 0
    statuses = {d["status"] for d in p["config_diagnostics"]}
    assert statuses == {"empty", "ok"}
    assert p["analysis_complete"] is True


def test_e_explicit_missing_config_is_visible_failure(tmp_path, capsys):
    missing = tmp_path / "missing.json"
    code = cli.main([
        "audit", "--no-discover", "--config", str(missing),
        "--require-complete", "--fail-on", "never", "--format", "json",
    ])
    p = json.loads(capsys.readouterr().out)
    assert code == 1
    assert p["configs_failed"] == 1 and p["configs_requested"] == 1
    assert p["config_diagnostics"][0]["status"] == "not_found"


def test_fg_permission_and_encoding_failures_in_cli(tmp_path, monkeypatch, capsys):
    denied = write_json(tmp_path / "denied.json", {"mcpServers": {"a": {"command": "x"}}})
    bad_utf = tmp_path / "bad.json"
    bad_utf.write_bytes(b"\xff\xfe{")

    real_rb = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes",
        lambda self: (_ for _ in ()).throw(PermissionError("no")) if self == denied else real_rb(self),
    )
    code = cli.main([
        "audit", "--no-discover", "--config", str(denied), "--config", str(bad_utf),
        "--require-complete", "--fail-on", "never", "--format", "json",
    ])
    p = json.loads(capsys.readouterr().out)
    assert code == 1 and p["configs_failed"] == 2
    assert {d["status"] for d in p["config_diagnostics"]} == {"permission_denied", "encoding_error"}


def test_h_non_object_root_config_in_cli(tmp_path, capsys):
    cfg = write_json(tmp_path / "arr.json", [1, 2])
    code = cli.main([
        "audit", "--no-discover", "--config", str(cfg),
        "--require-complete", "--fail-on", "never", "--format", "json",
    ])
    p = json.loads(capsys.readouterr().out)
    assert code == 1 and p["configs_failed"] == 1
    assert p["config_diagnostics"][0]["status"] == "invalid_root"


def test_i_consecutive_audits_have_no_diagnostic_or_global_crosstalk(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    good = write_json(tmp_path / "good.json", {"mcpServers": {"m": {"command": "mock-a"}}})
    monkeypatch.setattr(cli, "_introspect", lambda s, t: ([mk_tool()], None, None))
    monkeypatch.setattr(cli, "discover", lambda cwd=None: [])

    cli.main(["audit", "--no-discover", "--config", str(bad), "--fail-on", "never", "--format", "json"])
    p1 = json.loads(capsys.readouterr().out)
    assert p1["configs_failed"] == 1

    cli.main([
        "audit", "--no-discover", "--config", str(good),
        "--probe", "--require-complete", "--format", "json",
    ])
    cap = capsys.readouterr()
    p2 = json.loads(cap.out)
    assert p2["configs_failed"] == 0 and p2["configs_loaded"] == 1
    assert p2["analysis_complete"] is True
    assert p2["config_diagnostics"][0]["path"] != str(bad)
    assert str(bad) not in cap.out + cap.err
    assert discovery.TOML_SKIPPED == []


def test_j_baseline_cannot_hide_config_failure_or_coverage(tmp_path, monkeypatch, capsys):
    good = write_json(tmp_path / "a.json", {"mcpServers": {"m": {"command": "mock-a"}}})
    bad = tmp_path / "b.json"
    bad.write_text("{", encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    monkeypatch.setattr(
        cli, "_introspect",
        lambda s, t: ([Tool.from_raw({"name": "Bad Name", "description": "", "inputSchema": {}})], None, None),
    )

    # Record baseline (includes config-level/tool-level findings present).
    cli.main([
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
        "--write-baseline", str(baseline), "--fail-on", "never",
    ])
    capsys.readouterr()

    # Baseline suppresses all findings produced by this run? Even if some findings
    # are new, add AGT105 via failing server to have suppressible findings too.
    monkeypatch.setattr(cli, "_introspect", lambda s, t: ([], "boom", None))
    cli.main([
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
        "--write-baseline", str(baseline), "--fail-on", "never",
    ])
    capsys.readouterr()
    code = cli.main([
        "audit", "--no-discover", "--config", str(good), "--config", str(bad),
        "--baseline", str(baseline), "--require-complete", "--fail-on", "never",
        "--format", "json",
    ])
    cap = capsys.readouterr()
    p = json.loads(cap.out)
    assert code == 1
    assert p["configs_failed"] == 1
    assert p["analysis_complete"] is False


def test_k_fail_on_never_with_and_without_require_complete_matrix(tmp_path, capsys):
    good = write_json(tmp_path / "a.json", {"mcpServers": {"m": {"command": "mock-a"}}})
    bad = tmp_path / "b.json"
    bad.write_text("{", encoding="utf-8")

    base = ["audit", "--no-discover", "--config", str(good), "--config", str(bad), "--probe"]
    monkeypatch = __import__("pytest").MonkeyPatch()
    try:
        monkeypatch.setattr(cli, "_introspect", lambda s, t: ([mk_tool()], None, None))
        assert cli.main([*base, "--fail-on", "never"]) == 0
        capsys.readouterr()
        assert cli.main([*base, "--fail-on", "never", "--require-complete"]) == 1
        capsys.readouterr()
        # Clean run passes both under fail-on never.
        assert cli.main([
            "audit", "--no-discover", "--config", str(good), "--probe",
            "--fail-on", "never", "--require-complete",
        ]) == 0
    finally:
        monkeypatch.undo()


def test_autodiscovery_missing_candidates_are_not_reported_as_broken(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(discovery, "HOME", tmp_path / "home")
    monkeypatch.setattr(discovery, "_platform_app_dir", lambda: tmp_path / "appdata")
    monkeypatch.setattr(cli, "discover", lambda cwd=None: discovery.discover(cwd=tmp_path / "empty-cwd"))
    # A broken config that exists on disk IS discovered and reported.
    cursor_cfg = tmp_path / "home" / ".cursor" / "mcp.json"
    cursor_cfg.parent.mkdir(parents=True)
    cursor_cfg.write_text("{", encoding="utf-8")

    code = cli.main(["audit", "--fail-on", "never", "--format", "json"])
    p = json.loads(capsys.readouterr().out)
    assert code == 0
    assert p["configs_requested"] == 1  # only the one existing config, not ~60 absent candidates
    assert p["configs_failed"] == 1
    assert p["config_diagnostics"][0]["status"] == "invalid_json"


def test_sarif_carries_config_and_completeness_metadata(tmp_path):
    from agentcheckup.engine import Report

    r = Report(
        kind="audit",
        server_count=1,
        servers_inspected=0,
        servers_unverified=1,
        configs_requested=2,
        configs_loaded=1,
        configs_failed=1,
        config_diagnostics=[{"path": "b.json", "status": "invalid_json", "ok": False, "detail": "invalid JSON", "server_count": 0}],
    )
    s = json.loads(render_sarif(r))
    props = s["runs"][0]["properties"]
    assert props["configsFailed"] == 1 and props["analysisComplete"] is False
    j = json.loads(render_json(r))
    assert j["configs_failed"] == 1 and j["analysis_complete"] is False
