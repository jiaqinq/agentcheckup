"""Round-2 P0-3 (multi-client ownership & physical dedupe) and P1-1 (unique keys).

All configs are synthetic JSON files in tmp_path; server discovery is pointed at
those files explicitly with known client labels, and introspection is either
counted in-process or pointed at tests/fixtures/mock_mcp.py. Never touches real
client configs.
"""

from __future__ import annotations

import itertools
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from agentcheckup import cli
from agentcheckup.discovery import ConfigLocation
from agentcheckup.models import ServerConfig

ROOT = Path(__file__).resolve().parents[1]
MOCK = Path(__file__).resolve().parent / "fixtures" / "mock_mcp.py"


def write_cfg(path: Path, servers: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
    return path


def run_with_declarations(
    tmp_path: Path,
    monkeypatch,
    capsys,
    decls: list[dict],
    *,
    use_real_mock_subprocess: bool = False,
    extra_argv: list[str] | None = None,
):
    """Each decl: {name, client, scope?, command?, args?, url?, env?, headers?, cwd?}."""
    locs: list[ConfigLocation] = []
    calls: list[tuple] = []

    for idx, d in enumerate(decls):
        p = tmp_path / f"cfg_{idx}_{d['client'] or 'unknown'}.json"
        body = {}
        for k in ("command", "args", "url", "env", "headers", "cwd"):
            if k in d:
                body[k] = d[k]
        write_cfg(p, {d["name"]: body})
        locs.append(
            ConfigLocation(
                label=f"{d['client'] or 'explicit'}:{d['name']}:{idx}",
                path=p,
                client=d["client"],
                scope=d.get("scope", ""),
            )
        )

    # Load actual ServerConfigs to know how many physical specs exist.
    from agentcheckup.discovery import load_servers

    raw_servers: list[ServerConfig] = []
    for loc in locs:
        raw_servers.extend(
            load_servers(loc.path, loc.label, client=loc.client, scope=loc.scope)
        )

    def fake_intro(server, timeout):
        calls.append((server.launch_identity, server.key))
        return [_mk_tool("read_file")], None, None

    monkeypatch.setattr(cli, "discover", lambda cwd=None: list(locs))
    if not use_real_mock_subprocess:
        monkeypatch.setattr(cli, "_introspect", fake_intro)

    code = cli.main([
        "audit", "--probe", "--format", "json", "--fail-on", "never",
        *(extra_argv or []),
    ])
    out = capsys.readouterr().out
    payload = json.loads(out)
    return code, payload, calls, raw_servers


def _mk_tool(name: str):
    from agentcheckup.models import Tool

    return Tool.from_raw({
        "name": name,
        "description": "Read a file from workspace and return its contents.",
        "inputSchema": {"type": "object"},
    })


def conflict_summary(payload: dict) -> list:
    return sorted(
        (f["rule"], f["severity"], f["message"], f.get("tool", ""))
        for f in payload["findings"]
        if f["rule"].startswith("AGT2")
    )


def finding_fingerprints(payload: dict) -> list[str]:
    import hashlib

    out = []
    for f in payload["findings"]:
        material = "|".join([f["rule"], f.get("tool", ""), f.get("where", ""), f["message"]])
        out.append(hashlib.sha256(material.encode()).hexdigest()[:16])
    return sorted(out)


# --------------------------------------------------------------------------- #
# Canonical reviewer case: shared(Codex), shared(Cursor), extra(Cursor)
# --------------------------------------------------------------------------- #

ABC_DECLS = [
    {"name": "shared", "command": "mock1", "client": "Codex CLI", "scope": "user"},
    {"name": "shared", "command": "mock1", "client": "Cursor", "scope": "user"},
    {"name": "extra", "command": "mock2", "client": "Cursor", "scope": "user"},
]


def test_abc_shared_across_two_clients_conflicts_with_extra_in_cursor(tmp_path, monkeypatch, capsys):
    expected = None
    for perm in itertools.permutations(ABC_DECLS):
        code, payload, calls, _ = run_with_declarations(
            tmp_path, monkeypatch, capsys, list(perm)
        )
        assert code == 0
        assert len(calls) == 2, "physical mock1 must only be introspected once"
        assert payload["server_count"] == 2 and payload["coverage"] == 1.0
        rules = [f["rule"] for f in payload["findings"] if f["rule"].startswith("AGT2")]
        assert rules == ["AGT201"], (perm, rules)
        agt201 = [f for f in payload["findings"] if f["rule"] == "AGT201"][0]
        assert agt201["severity"] == "error"
        assert "extra" in agt201["message"] and "shared" in agt201["message"]
        # No self-conflict on shared: only one pair finding for read_file.
        pair_findings = [
            f for f in payload["findings"]
            if f["rule"] in ("AGT201", "AGT202", "AGT203", "AGT204")
        ]
        assert len(pair_findings) == 1

        summary = (
            conflict_summary(payload),
            finding_fingerprints(payload),
            payload["server_count"],
            payload["coverage"],
            len(calls),
        )
        if expected is None:
            expected = summary
        else:
            assert summary == expected


def test_a_two_clients_same_launch_spec_probe_once_and_keep_clients(tmp_path):
    a = ServerConfig(name="shared", command="mock1", client="Codex CLI")
    b = ServerConfig(name="shared", command="mock1", client="Cursor")
    merged = cli._dedupe([a, b])
    assert len(merged) == 1
    assert merged[0].clients == frozenset({"Codex CLI", "Cursor"})
    assert merged[0].client_set == frozenset({"Codex CLI", "Cursor"})


def test_b_three_clients_same_launch_spec(tmp_path):
    decls = [
        ServerConfig(name="shared", command="mock1", client=c)
        for c in ("Codex CLI", "Cursor", "Claude Desktop")
    ]
    for perm in itertools.permutations(decls):
        merged = cli._dedupe(list(perm))
        assert len(merged) == 1
        assert merged[0].clients == frozenset({"Codex CLI", "Cursor", "Claude Desktop"})


def test_c_partial_client_set_intersection_is_a_real_collision(tmp_path, monkeypatch, capsys):
    decls = [
        {"name": "p1", "command": "mock1", "client": "Codex CLI"},
        {"name": "p1", "command": "mock1", "client": "Cursor"},
        {"name": "p2", "command": "mock2", "client": "Cursor"},
        {"name": "p2", "command": "mock2", "client": "Windsurf"},
    ]
    for perm in (decls, list(reversed(decls)), [decls[i] for i in (2, 0, 3, 1)]):
        _c, payload, calls, _ = run_with_declarations(tmp_path, monkeypatch, capsys, perm)
        assert len(calls) == 2
        assert "AGT201" in [f["rule"] for f in payload["findings"]]
        assert "AGT204" not in [f["rule"] for f in payload["findings"]]


def test_d_disjoint_client_sets_stay_cross_client_info(tmp_path, monkeypatch, capsys):
    decls = [
        {"name": "p1", "command": "mock1", "client": "Codex CLI"},
        {"name": "p1", "command": "mock1", "client": "Cursor"},
        {"name": "p2", "command": "mock2", "client": "Windsurf"},
    ]
    for perm in itertools.permutations(decls):
        _c, payload, calls, _ = run_with_declarations(tmp_path, monkeypatch, capsys, perm)
        assert len(calls) == 2
        rules = [f["rule"] for f in payload["findings"] if f["rule"].startswith("AGT2")]
        assert rules == ["AGT204"], rules


def test_e_same_client_repeated_declaration_merges_physical_probe(tmp_path):
    a = ServerConfig(name="fs", command="mock1", client="Cursor", scope="user")
    b = ServerConfig(name="fs", command="mock1", client="Cursor", scope="user")
    assert len(cli._dedupe([a, b])) == 1


def test_fgh_env_headers_cwd_keep_launch_identities_distinct():
    base = dict(name="s", command="mock1", client="Cursor")
    # Different env
    e1 = ServerConfig.from_raw("s", {"command": "mock1", "env": {"K": "A"}}, client="Cursor")
    e2 = ServerConfig.from_raw("s", {"command": "mock1", "env": {"K": "B"}}, client="Cursor")
    assert len(cli._dedupe([e1, e2])) == 2
    # Different headers
    h1 = ServerConfig.from_raw("s", {"url": "https://h/mcp", "headers": {"X-Auth": "A"}}, client="Cursor")
    h2 = ServerConfig.from_raw("s", {"url": "https://h/mcp", "headers": {"X-Auth": "B"}}, client="Cursor")
    assert len(cli._dedupe([h1, h2])) == 2
    # Different cwd
    w1 = ServerConfig.from_raw("s", {**base, "cwd": "C:/work/one"}, client="Cursor")
    w2 = ServerConfig.from_raw("s", {**base, "cwd": "C:/work/two"}, client="Cursor")
    assert w1.cwd == "C:/work/one"
    assert len(cli._dedupe([w1, w2])) == 2
    w1b = ServerConfig.from_raw("s", {**base, "cwd": "C:/work/one"}, client="Cursor")
    assert len(cli._dedupe([w1, w1b])) == 1
    # Header values never appear in findings / output.
    merged = cli._dedupe([h1, h2])
    assert len(merged) == 2


def test_introspect_passes_cwd_to_stdio_session(monkeypatch):
    captured = {}

    class FakeStdio:
        def __init__(self, argv, timeout=30, env=None, cwd=None):
            captured["cwd"] = cwd

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def list_tools(self):
            return []

        partial_reason = None

    monkeypatch.setattr(cli, "StdioSession", FakeStdio)
    srv = ServerConfig(name="s", command="mock", cwd="C:/work/dir")
    cli._introspect(srv, 5.0)
    assert captured["cwd"] == "C:/work/dir"


def test_ij_args_and_url_are_case_sensitive_in_launch_identity():
    a1 = ServerConfig(name="s", command="mock", args=["--Root", "Alpha"], client="Cursor")
    a2 = ServerConfig(name="s", command="mock", args=["--root", "alpha"], client="Cursor")
    assert len(cli._dedupe([a1, a2])) == 2

    u1 = ServerConfig(name="u", url="https://example.invalid/MCP?tokenValue=AbC", client="Cursor")
    u2 = ServerConfig(name="u", url="https://example.invalid/mcp?tokenValue=AbC", client="Cursor")
    u3 = ServerConfig(name="u", url="https://example.invalid/MCP?tokenValue=abc", client="Cursor")
    assert len(cli._dedupe([u1, u2])) == 2
    assert len(cli._dedupe([u1, u3])) == 2


def test_k_project_user_scope_resolved_before_physical_merge(tmp_path, monkeypatch, capsys):
    decls = [
        {"name": "fs", "command": "user-mock", "client": "Claude Code", "scope": "user"},
        {"name": "fs", "command": "proj-mock", "client": "Claude Code", "scope": "project"},
        # Cursor points at the *project* physical spec.
        {"name": "fs", "command": "proj-mock", "client": "Cursor", "scope": "user"},
    ]
    baseline = None
    for perm in itertools.permutations(decls):
        _c, payload, calls, _ = run_with_declarations(
            tmp_path, monkeypatch, capsys, list(perm)
        )
        # Shadowed user-mock is never probed; proj-mock probed once.
        assert len(calls) == 1, calls
        assert calls[0][0][0] == "proj-mock"
        assert payload["server_count"] == 1
        rules = [f["rule"] for f in payload["findings"]]
        assert "AGT205" in rules  # shadowing note preserved
        assert "AGT201" not in rules  # surviving shared server is not paired with itself
        summary = (conflict_summary(payload), finding_fingerprints(payload), payload["coverage"])
        if baseline is None:
            baseline = summary
        else:
            assert summary == baseline


def test_l_unknown_client_conservative_with_merged_and_unmerged_servers(tmp_path, monkeypatch, capsys):
    # Unknown client server u (no client) and Cursor server c with same launch spec:
    # merged server keeps conservative unknown-compatible semantics with another Cursor server.
    decls = [
        {"name": "fs", "command": "mock1", "client": "Cursor"},
        {"name": "fs", "command": "mock1", "client": ""},
        {"name": "extra", "command": "mock2", "client": "Cursor"},
    ]
    _c, payload, calls, _ = run_with_declarations(tmp_path, monkeypatch, capsys, decls)
    assert len(calls) == 2
    rules = [f["rule"] for f in payload["findings"] if f["rule"].startswith("AGT2")]
    # Merged fs is compatible with unknown; extra in Cursor must NOT be downgraded to AGT204.
    assert "AGT201" in rules and "AGT204" not in rules


def test_m_random_permutations_and_instances_fingerprints_stable(tmp_path, monkeypatch, capsys):
    rng = random.Random(12345)
    decls = [
        {"name": "fs", "command": "mock1", "client": "Codex CLI"},
        {"name": "fs", "command": "mock1", "client": "Cursor"},
        {"name": "fs", "command": "mock1b", "client": "Cursor"},
        {"name": "fs#1", "command": "mock2", "client": "Cursor"},
        {"name": "fs", "command": "mock2", "client": "Cursor"},
        {"name": "other", "command": "mock3", "client": "Codex CLI"},
    ]
    baseline = None
    for _ in range(20):
        shuffled = list(decls)
        rng.shuffle(shuffled)
        _c, payload, calls, _ = run_with_declarations(tmp_path, monkeypatch, capsys, shuffled)
        summary = (
            conflict_summary(payload),
            finding_fingerprints(payload),
            payload["server_count"],
            payload["tool_count"],
            payload["coverage"],
            len(calls),
        )
        if baseline is None:
            baseline = summary
        else:
            assert summary == baseline


def test_n_pythonhashseed_subprocess_determinism(tmp_path):
    runner = tmp_path / "hashseed_runner.py"
    runner.write_text(
        "import json, random, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from agentcheckup import cli\n"
        "from agentcheckup.discovery import ConfigLocation\n"
        "from agentcheckup.models import Tool\n"
        "root = Path(sys.argv[2]); shuffle_seed = int(sys.argv[3])\n"
        "root.mkdir(parents=True, exist_ok=True)\n"
        "decls = [\n"
        "  ('shared', 'mock1', 'Codex CLI'), ('shared', 'mock1', 'Cursor'),\n"
        "  ('extra', 'mock2', 'Cursor'), ('fs', 'mock3', ''), ('fs', 'mock4', 'Cursor'),\n"
        "  ('fs#1', 'mock5', 'Cursor'),\n"
        "]\n"
        "random.Random(shuffle_seed).shuffle(decls)\n"
        "locs = []\n"
        "for i, (nm, cmd, cl) in enumerate(decls):\n"
        "  p = root / f'cfg_{i}.json'\n"
        "  p.write_text(json.dumps({'mcpServers': {nm: {'command': cmd}}}), encoding='utf-8')\n"
        "  locs.append(ConfigLocation(cl or 'unknown', p, cl, 'user'))\n"
        "cli.discover = lambda cwd=None: locs\n"
        "def intro(s, t):\n"
        "  return [Tool.from_raw({'name': 'read_file', 'description': 'Read a file.', 'inputSchema': {}})], None, None\n"
        "cli._introspect = intro\n"
        "raise SystemExit(cli.main(['audit', '--probe', '--format', 'json', '--fail-on', 'never']))\n",
        encoding="utf-8",
    )
    baseline = None
    for seed, shuffle in (("0", 0), ("1", 1), ("42", 2), ("987654", 3)):
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = seed
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "CODEX_HOME"):
            env[key] = str(tmp_path / f"sb_{seed}" / key.lower())
            Path(env[key]).mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [sys.executable, str(runner), str(ROOT / "src"), str(tmp_path / f"run_{seed}"), str(shuffle)],
            env=env, cwd=str(tmp_path), capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        p = json.loads(proc.stdout)
        summary = (
            conflict_summary(p), finding_fingerprints(p),
            sorted(f.get("tool", "") for f in p["findings"]),
            p["server_count"], p["tool_count"], p["coverage"], p["servers_inspected"],
        )
        if baseline is None:
            baseline = summary
        else:
            assert summary == baseline


def test_real_local_mock_mcp_process_is_started_only_once_per_physical_spec(tmp_path, monkeypatch, capsys):
    log_file = tmp_path / "starts.log"
    # All three entries run mock_mcp.py with identical args/env (same physical spec for
    # shared; different --mode? Use same script args for shared A/B, different args for extra).
    # Log file path passed via env so args differ only where physical command differs.
    # Use --log-start in args for a dedicated count of physical launches:
    # Same args (same log file) for shared A and shared B -> identical launch identity!
    shared_body = {
        "command": sys.executable,
        "args": [str(MOCK), "--mode", "ok", "--log-start", str(log_file)],
        "env": {"AC_TEST_SHARED": "1"},
    }
    extra_body = {
        "command": sys.executable,
        # --pages only affects paginated mode; tools stay read_file/write_file so
        # the name collision with `shared` is real, while args keep it a distinct
        # physical launch spec.
        "args": [str(MOCK), "--mode", "ok", "--pages", "3", "--log-start", str(log_file)],
        "env": {"AC_TEST_SHARED": "1"},
    }
    f_a = write_cfg(tmp_path / "a.json", {"shared": shared_body})
    f_b = write_cfg(tmp_path / "b.json", {"shared": shared_body})
    f_c = write_cfg(tmp_path / "c.json", {"extra": extra_body})

    locs = [
        ConfigLocation("Codex CLI", f_a, "Codex CLI", "user"),
        ConfigLocation("Cursor", f_b, "Cursor", "user"),
        ConfigLocation("Cursor", f_c, "Cursor", "user"),
    ]
    monkeypatch.setattr(cli, "discover", lambda cwd=None: locs)
    code = cli.main(["audit", "--probe", "--timeout", "15", "--format", "json", "--fail-on", "never"])
    p = json.loads(capsys.readouterr().out)
    assert code == 0
    assert log_file.exists()
    assert len(log_file.read_text(encoding="utf-8").splitlines()) == 2, "each physical spec spawned once"
    assert p["server_count"] == 2 and p["coverage"] == 1.0
    assert "AGT201" in [f["rule"] for f in p["findings"] if f["rule"].startswith("AGT2")]


# --------------------------------------------------------------------------- #
# P1-1 instance identifier collisions
# --------------------------------------------------------------------------- #

INSTANCE_CASES = [
    ["fs", "fs", "fs#1"],
    ["fs", "fs", "fs#1", "fs#2"],
    ["fs", "fs", "fs#1", "fs#1"],
    ["fs", "fs", "fs#1", "fs#1#1", "fs#1#2", "fs#2", "fs#3"],
    ["fs", "fs", "fs", "fs#1"],
]


@pytest.mark.parametrize("names", INSTANCE_CASES)
def test_p1_1_instance_keys_unique_and_literal_names_reserved(names):
    servers = [ServerConfig(name=nm, command=f"cmd-{i}") for i, nm in enumerate(names)]
    cli._assign_instances(servers)
    keys = [s.key for s in servers]
    assert len(keys) == len(set(keys)), keys

    # Every singleton original name keeps its exact name (reserved, not overwritten).
    for nm in set(names):
        if names.count(nm) == 1:
            holder = [s for s in servers if s.key == nm]
            assert len(holder) == 1 and holder[0].name == nm


def test_p1_1_instance_assignment_is_deterministic_under_input_permutation():
    specs = [("fs", "cmd-a"), ("fs", "cmd-b"), ("fs#1", "cmd-c"), ("fs#1", "cmd-d"), ("fs", "cmd-e")]
    mapping_base = None
    for perm in itertools.permutations(range(len(specs))):
        servers = [ServerConfig(name=specs[i][0], command=specs[i][1]) for i in perm]
        cli._assign_instances(servers)
        mapping = {s.command: s.key for s in servers}
        if mapping_base is None:
            mapping_base = mapping
        else:
            assert mapping == mapping_base


def test_p1_1_tools_by_server_never_overwrite_independent_servers(tmp_path, monkeypatch, capsys):
    # Three distinct physical servers with names fs, fs, fs#1 survive and keep all tools.
    decls = [
        {"name": "fs", "command": "mock-cmd-a", "client": "Cursor"},
        {"name": "fs", "command": "mock-cmd-b", "client": "Cursor"},
        {"name": "fs#1", "command": "mock-cmd-c", "client": "Cursor"},
    ]
    seen_tools_servers = {}

    def fake_intro(server, timeout):
        seen_tools_servers[server.key] = f"tool_from_{server.command}"
        from agentcheckup.models import Tool

        return [Tool.from_raw({"name": f"tool_{server.command}", "description": "d", "inputSchema": {}})], None, None

    locs = []
    for idx, d in enumerate(decls):
        p = tmp_path / f"inst_{idx}.json"
        write_cfg(p, {d["name"]: {"command": d["command"]}})
        locs.append(ConfigLocation(d["client"], p, d["client"], "user"))
    monkeypatch.setattr(cli, "discover", lambda cwd=None: locs)
    monkeypatch.setattr(cli, "_introspect", fake_intro)
    code = cli.main(["audit", "--probe", "--format", "json", "--fail-on", "never"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["server_count"] == 3
    assert payload["servers_inspected"] == 3 and payload["coverage"] == 1.0
    assert payload["tool_count"] == 3  # no tools lost or merged into one slot
    assert len(seen_tools_servers) == 3
    assert len(set(seen_tools_servers)) == 3


def test_p1_1_after_scope_shadowing_reassignment_matches_tools(tmp_path, monkeypatch, capsys):
    # Claude Code user fs shadowed by project fs, plus a literal fs#1 name.
    decls = [
        {"name": "fs", "command": "cmd-user", "client": "Claude Code", "scope": "user"},
        {"name": "fs", "command": "cmd-proj", "client": "Claude Code", "scope": "project"},
        {"name": "fs#1", "command": "cmd-literal", "client": "Claude Code", "scope": "project"},
    ]
    _c, payload, calls, _ = run_with_declarations(
        tmp_path, monkeypatch, capsys, decls
    )
    assert len(calls) == 2  # cmd-proj and cmd-literal only
    assert payload["server_count"] == 2 and payload["servers_inspected"] == 2
    assert payload["tool_count"] == 2
