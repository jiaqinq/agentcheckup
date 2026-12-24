"""Round-3 P0-3: camelCase / PascalCase / acronym URL parameters must be redacted.

All URLs use example.invalid and synthetic markers only. No network calls.
"""

from __future__ import annotations

import json

import pytest

from agentcheckup import cli
from agentcheckup.http import (
    _is_sensitive_param,
    redact_url,
    sanitize_text,
    server_secret_values,
)

SENSITIVE = [
    # existing forms that must keep working
    "token", "access_token", "refresh_token", "api_key", "API_KEY",
    "authorization", "signature", "password", "sessionid",
    # new camelCase / PascalCase / acronym forms
    "accessToken", "refreshToken", "idToken", "apiKey", "ApiKey", "APIKey",
    "clientSecret", "authToken", "bearerToken", "sessionToken", "privateKey",
    "secretKey", "access-token", "refresh-token",
    # mixed casing variants
    "AccessToken", "REFRESHTOKEN", "AcCeSsToKeN", "x-api-key", "XAuthToken",
]

NOT_SENSITIVE = [
    "monkey", "keyboard", "keyframe", "tokenization", "page", "limit", "offset", "model",
]


@pytest.mark.parametrize("name", SENSITIVE)
def test_sensitive_parameter_names_detected(name):
    assert _is_sensitive_param(name) is True, name


@pytest.mark.parametrize("name", NOT_SENSITIVE)
def test_non_sensitive_parameter_names_not_flagged(name):
    assert _is_sensitive_param(name) is False, name


def test_reviewer_exact_url_redacts_both_camelcase_tokens():
    url = "https://example.invalid/mcp?accessToken=TEST_ONLY_MARKER&refreshToken=TEST_OTHER"
    out = redact_url(url)
    assert "TEST_ONLY_MARKER" not in out
    assert "TEST_OTHER" not in out
    assert out == (
        "https://example.invalid/mcp?accessToken=<redacted>&refreshToken=<redacted>"
    )
    # server_secret_values sees both values too (used to scrub failure text)
    secrets = server_secret_values(url)
    assert "TEST_ONLY_MARKER" in secrets and "TEST_OTHER" in secrets


def test_non_sensitive_params_remain_readable():
    url = (
        "https://example.invalid/mcp?page=2&limit=10&offset=5&model=gpt&monkey=banana"
        "&keyboard=mech&keyframe=7&tokenization=fast&accessToken=MARK"
    )
    out = redact_url(url)
    for keep in ("page=2", "limit=10", "offset=5", "model=gpt", "monkey=banana",
                 "keyboard=mech", "keyframe=7", "tokenization=fast"):
        assert keep in out, (keep, out)
    assert "MARK" not in out
    assert "accessToken=<redacted>" in out


def test_fragment_and_query_use_the_same_rules():
    url = "https://example.invalid/mcp?apiKey=Q_MARK#accessToken=F_MARK&page=1"
    out = redact_url(url)
    assert "Q_MARK" not in out and "F_MARK" not in out
    assert "apiKey=<redacted>" in out
    assert "accessToken=<redacted>" in out
    assert "page=1" in out


@pytest.mark.parametrize(
    ("raw_key", "marker"),
    [
        ("accessToken", "M1"),
        ("access%54oken", "M2"),      # encoded 'T'
        ("api%4Bey", "M3"),           # encoded 'K'
        ("%61ccessToken", "M4"),      # encoded 'a'
        ("clientSecret", "M5"),
        ("privateKey", "M6"),
        ("idToken", "M7"),
        ("APIKey", "M8"),
    ],
)
def test_url_encoded_and_camel_keys_redacted(raw_key, marker):
    url = f"https://example.invalid/mcp?{raw_key}={marker}&page=7"
    out = redact_url(url)
    assert marker not in out
    assert "page=7" in out


def test_duplicate_and_mixed_case_sensitive_params_all_masked():
    url = (
        "https://example.invalid/mcp?accessToken=DUP_ONE&accessToken=DUP_TWO"
        "&AcCeSsToKeN=DUP_THREE&REFRESHTOKEN=DUP_FOUR&page=3"
    )
    out = redact_url(url)
    for m in ("DUP_ONE", "DUP_TWO", "DUP_THREE", "DUP_FOUR"):
        assert m not in out
    assert "page=3" in out


def test_dry_run_redacts_camelcase_markers_and_keeps_url_readable(tmp_path, capsys, monkeypatch):
    url = (
        "https://example.invalid/mcp?accessToken=TEST_ONLY_MARKER"
        "&refreshToken=TEST_OTHER&page=4&model=gpt"
    )
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"mcpServers": {"remote": {"url": url}}}), encoding="utf-8")

    def forbidden(*a, **kw):
        raise AssertionError("dry-run must not execute or connect")

    monkeypatch.setattr(cli, "_introspect", forbidden)
    monkeypatch.setattr(cli, "HttpSession", forbidden)
    monkeypatch.setattr(cli, "StdioSession", forbidden)
    assert cli.main(["audit", "--no-discover", "--config", str(cfg), "--dry-run"]) == 0
    cap = capsys.readouterr()
    combined = cap.out + cap.err
    assert "TEST_ONLY_MARKER" not in combined
    assert "TEST_OTHER" not in combined
    assert "example.invalid/mcp" in combined
    assert "page=4" in combined and "model=gpt" in combined


def test_failure_reasons_json_sarif_and_baseline_free_of_camelcase_markers(
    tmp_path, capsys, monkeypatch
):
    url = "https://example.invalid/mcp?accessToken=FAIL_CAMEL_ONE&refreshToken=FAIL_CAMEL_TWO"
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"mcpServers": {"remote": {"url": url}}}), encoding="utf-8")

    def leaky_failure(server, timeout):
        return [], f"could not reach {server.url}", None

    monkeypatch.setattr(cli, "_introspect", leaky_failure)
    baseline = tmp_path / "baseline.json"
    jout = tmp_path / "out.json"
    sout = tmp_path / "out.sarif"
    for fmt in ("text", "json", "sarif"):
        assert cli.main([
            "audit", "--no-discover", "--config", str(cfg), "--probe",
            "--format", fmt, "--verbose", "--fail-on", "never",
            "--write-baseline", str(baseline), "--json-out", str(jout), "--sarif-out", str(sout),
        ]) == 0
        cap = capsys.readouterr()
        blobs = [cap.out, cap.err, jout.read_text(encoding="utf-8"), sout.read_text(encoding="utf-8")]
        if baseline.exists():
            blobs.append(baseline.read_text(encoding="utf-8"))
        for blob in blobs:
            assert "FAIL_CAMEL_ONE" not in blob and "FAIL_CAMEL_TWO" not in blob


def test_internal_url_and_headers_unchanged_by_redaction(tmp_path, monkeypatch):
    from agentcheckup.http import HttpSession

    raw = "https://example.invalid/mcp?accessToken=KEEP_ME&page=1"
    session = HttpSession(raw, headers={"Authorization": "Bearer KEEP_HEADER"})
    assert session.url == raw
    assert session.extra_headers == {"Authorization": "Bearer KEEP_HEADER"}
    assert "KEEP_ME" in server_secret_values(raw)


def test_sanitize_text_removes_camelcase_secret_values():
    url = "https://example.invalid/mcp?accessToken=SAN_MARK&page=2"
    secrets = server_secret_values(url)
    text = sanitize_text(f"error at {url} token=SAN_MARK", secrets)
    assert "SAN_MARK" not in text
    assert "example.invalid/mcp" in text
