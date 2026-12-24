"""Reliability and bounded-resource guarantees for conflict detection (0.11.0).

Every test builds synthetic ToolRefs in memory: no configs are discovered, no
servers are started, and nothing touches the network.
"""

from __future__ import annotations

import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from agentcheckup import conflicts as C
from agentcheckup.conflicts import MAX_PER_GROUP, ToolRef, analyze_conflicts, detect_conflicts
from agentcheckup.models import Tool

ROOT = Path(__file__).resolve().parents[1]

DESC_DOC = "Read a document from the workspace and return its contents."


def mkref(
    server: str,
    name: str,
    desc: str = "",
    *,
    client: str = "",
    scope: str = "",
    server_name: str = "",
) -> ToolRef:
    tool = Tool.from_raw({"name": name, "description": desc, "inputSchema": {"type": "object"}})
    return ToolRef(
        server=server,
        tool=tool,
        client=client,
        scope=scope,
        server_name=server_name,
    )


@pytest.fixture
def score_counter(monkeypatch):
    """Count real is_ambiguous() invocations made by the detector."""
    real = C.is_ambiguous
    calls: list[tuple[str, str]] = []

    def spy(a: ToolRef, b: ToolRef, threshold: float = 0.55):
        calls.append((a.qualified, b.qualified))
        return real(a, b, threshold=threshold)

    monkeypatch.setattr(C, "is_ambiguous", spy)
    return calls


def _pair_set(found: list) -> set[frozenset[str]]:
    return {frozenset((c.a.qualified, c.b.qualified)) for c in found}


# --------------------------------------------------------------------------- #
# A. Client and scope isolation (Cases 1-6, A01-A09)
# --------------------------------------------------------------------------- #


def test_a04_cross_client_soft_overlap_is_not_flagged():
    found = detect_conflicts(
        [
            mkref("server_a", "read_document", DESC_DOC, client="Codex CLI"),
            mkref("server_b", "fetch_document", DESC_DOC, client="Cursor"),
        ]
    )
    assert "AGT203" not in {c.rule for c in found}


@pytest.mark.parametrize("clients", [("Codex CLI", "Codex CLI"), ("Codex CLI", "")])
def test_a02_a05_soft_overlap_still_flagged_within_client_or_unknown(clients):
    found = detect_conflicts(
        [
            mkref("server_a", "read_document", DESC_DOC, client=clients[0]),
            mkref("server_b", "fetch_document", DESC_DOC, client=clients[1]),
        ]
    )
    assert "AGT203" in {c.rule for c in found}


def test_a02_cross_client_exact_name_is_agt204_info_not_error():
    found = detect_conflicts(
        [
            mkref("server_a", "read_document", DESC_DOC, client="Codex CLI"),
            mkref("server_b", "read_document", DESC_DOC, client="Cursor"),
        ]
    )
    assert [c.rule for c in found] == ["AGT204"]
    assert found[0].severity.value == "info"


def test_a05_unknown_client_soft_does_not_become_cross_client_info():
    # Unknown client is conservative for soft conflicts, and never synthesises AGT204.
    found = detect_conflicts(
        [
            mkref("server_a", "read_document", DESC_DOC, client="Cursor"),
            mkref("server_b", "fetch_document", DESC_DOC, client=""),
        ]
    )
    assert {c.rule for c in found} == {"AGT203"}


def test_a06_same_server_name_across_scopes_is_config_level_only():
    refs = [
        mkref("fs#1", "read_document", DESC_DOC, client="Cursor", scope="user", server_name="fs"),
        mkref(
            "fs#2", "read_document", DESC_DOC, client="Cursor", scope="project", server_name="fs"
        ),
    ]
    assert detect_conflicts(refs) == []
    from agentcheckup.engine import lint_audit
    from agentcheckup.models import ServerConfig

    servers = [
        ServerConfig(
            name="fs", command="a", client="Cursor", scope="user", instance="fs#1"
        ),
        ServerConfig(
            name="fs", command="b", client="Cursor", scope="project", instance="fs#2"
        ),
    ]
    report = lint_audit(servers, {}, failures={})
    assert "AGT205" in {f.rule for f in report.findings}


def test_case6_different_servers_across_scopes_still_collide():
    refs = [
        mkref("s1", "read_file", DESC_DOC, client="Cursor", scope="user", server_name="alpha"),
        mkref("s2", "read_file", DESC_DOC, client="Cursor", scope="project", server_name="beta"),
    ]
    assert [c.rule for c in detect_conflicts(refs)] == ["AGT201"]


def test_a08_a09_same_server_internal_and_instances():
    # Same server instance: AGT004's job, not cross-server conflict.
    assert detect_conflicts([mkref("s1", "read_file"), mkref("s1", "read_file")]) == []
    # Different instances of a server with the same name: instance keys differ -> AGT201.
    found = detect_conflicts([mkref("fs#1", "read_file"), mkref("fs#2", "read_file")])
    assert [c.rule for c in found] == ["AGT201"]


# --------------------------------------------------------------------------- #
# B. Candidate budget (B01-B12)
# --------------------------------------------------------------------------- #


def _soft_pair_refs(pairs: int) -> list[ToolRef]:
    """Exactly `pairs` cross-server candidates, each sharing only one unique token.

    Pair i uses tokens {alpha_i, beta_i} and {alpha_i, gamma_i}: disjoint from
    every other pair, different raw names, different normalised signatures.
    """
    refs: list[ToolRef] = []
    for i in range(pairs):
        refs.append(mkref(f"a{i}", f"alpha{i}_beta{i}", DESC_DOC))
        refs.append(mkref(f"b{i}", f"alpha{i}_gamma{i}", DESC_DOC))
    return refs


@pytest.mark.parametrize("budget", [0, 1, 7, 100])
def test_b01_b03_scored_never_exceeds_budget(budget, score_counter):
    found, stats = analyze_conflicts(_soft_pair_refs(150), max_pairs=budget)
    assert len(score_counter) == budget
    assert stats.soft_pairs_scored == budget
    assert len(score_counter) <= budget
    assert all(c.rule != "AGT203" for c in found) or budget > 0


def test_b01_max_pairs_zero_still_runs_exact_and_normalised(score_counter):
    refs = [
        mkref("s1", "read_file", "a"),
        mkref("s2", "read_file", "b"),
        mkref("s3", "read_files", "c"),
    ]
    found, stats = analyze_conflicts(refs, max_pairs=0)
    assert len(score_counter) == 0
    assert stats.soft_pairs_scored == 0
    assert stats.soft_analysis_enabled is False
    assert {c.rule for c in found} == {"AGT201", "AGT202"}


def test_b04_budget_exactly_equal_to_candidates_is_not_truncated(score_counter):
    found, stats = analyze_conflicts(_soft_pair_refs(25), max_pairs=25)
    assert len(score_counter) == 25
    assert stats.soft_pairs_scored == 25
    assert stats.soft_analysis_truncated is False
    assert stats.status == "complete"
    assert len([c for c in found if c.rule == "AGT203"]) == 25


def test_b05_budget_smaller_than_candidates_is_truncated():
    _found, stats = analyze_conflicts(_soft_pair_refs(30), max_pairs=10)
    assert stats.soft_pairs_scored == 10
    assert stats.soft_analysis_truncated is True
    assert stats.status == "partial"


def test_b06_budget_larger_than_candidates_is_not_truncated():
    _found, stats = analyze_conflicts(_soft_pair_refs(10), max_pairs=50)
    assert stats.soft_pairs_scored == 10
    assert stats.soft_analysis_truncated is False


@pytest.mark.parametrize("bad", [-1, -100])
def test_b07_negative_budget_raises_value_error(bad):
    with pytest.raises(ValueError, match="max_pairs"):
        detect_conflicts([], max_pairs=bad)
    with pytest.raises(ValueError, match="max_pairs"):
        analyze_conflicts([], max_pairs=bad)


def test_b08_single_server_thousands_of_shared_tokens_is_bounded(score_counter):
    refs = [mkref("only_server", f"read_{i}", DESC_DOC) for i in range(3000)]
    found, stats = analyze_conflicts(refs, max_pairs=10)
    assert score_counter == []
    assert found == []
    assert stats.soft_pairs_scored == 0
    assert stats.soft_analysis_truncated is False


def test_b09_multiple_shared_tokens_do_not_duplicate_scoring(score_counter):
    # Many shared tokens, but each cross-server pair must be scored at most once.
    refs = [mkref(f"s{i}", "read_file_document_alpha", DESC_DOC) for i in range(12)]
    _found, stats = analyze_conflicts(refs, max_pairs=1000)
    assert len(score_counter) == stats.soft_pairs_scored
    assert len(score_counter) == len(set(score_counter))  # no pair scored twice
    assert stats.soft_analysis_truncated is False


def test_b10_high_frequency_token_does_not_starve_rare_token_pairs():
    # Common token shared by 60 tools on 60 servers, plus one rare discriminating pair.
    common = [
        mkref(f"c{i}", f"search_common_{i}", DESC_DOC) for i in range(60)
    ]
    rare = [
        mkref("ra", "read_zebraquark", DESC_DOC),
        mkref("rb", "fetch_zebraquark", DESC_DOC),
    ]
    # Rarest-first order must find the rare pair even with a tiny budget.
    found, stats = analyze_conflicts(common + rare, max_pairs=5)
    assert stats.soft_analysis_truncated is True  # plenty of other overlaps remain
    assert "AGT203" in {c.rule for c in found}


def test_b11_valid_candidates_after_many_invalid_ones_are_still_reached():
    # 400 cross-client pairs (never valid for soft) plus valid pairs on one client.
    refs = []
    for i in range(20):
        refs.append(mkref(f"cur{i}", f"read_item_{i}", DESC_DOC, client="Cursor"))
        refs.append(mkref(f"cod{i}", f"read_item_{i}", DESC_DOC, client="Codex CLI"))
    # Same-client pairs exist among cur* (Cursor) and cod* (Codex CLI); add an isolated
    # pair that shares a unique token so we can prove it is scored despite cross-client noise.
    refs += [
        mkref("v1", "read_uniquequark", DESC_DOC, client="Codex CLI"),
        mkref("v2", "fetch_uniquequark", DESC_DOC, client="Codex CLI"),
    ]
    found, stats = analyze_conflicts(refs, max_pairs=500)
    # Every soft pair must be client-compatible (AGT204 INFO is cross-client by design).
    by_q = {r.qualified: r for r in refs}
    for c in found:
        if c.rule != "AGT203":
            continue
        ra, rb = by_q[c.a.qualified], by_q[c.b.qualified]
        assert not ra.client or not rb.client or ra.client == rb.client
    pair_set = _pair_set(found)
    assert frozenset(("v1/read_uniquequark", "v2/fetch_uniquequark")) in pair_set


def test_b12_cross_client_candidates_do_not_consume_soft_budget(score_counter):
    refs = [
        mkref("cur", "read_alpha", "Unrelated weather report about rain.", client="Cursor"),
        mkref("x1", "read_beta", DESC_DOC, client="Codex CLI"),
        mkref("x2", "read_gamma", DESC_DOC, client="Codex CLI"),
    ]
    found, stats = analyze_conflicts(refs, max_pairs=1)
    assert len(score_counter) == 1
    # The one scoring budget unit goes to the same-client pair, not Cursor<->Codex.
    assert score_counter[0][0].startswith("x")
    assert "AGT203" in {c.rule for c in found}
    assert stats.soft_pairs_scored == 1


def test_dedup_exact_and_normalised_pairs_are_not_rescored(score_counter):
    refs = [
        mkref("s1", "read_file", DESC_DOC),
        mkref("s2", "read_file", DESC_DOC),
        mkref("s3", "read_files", DESC_DOC),
    ]
    analyze_conflicts(refs, max_pairs=100)
    assert score_counter == []


# --------------------------------------------------------------------------- #
# C. Per-group output limits (C01-C09)
# --------------------------------------------------------------------------- #


def test_c01_c02_c03_one_saturated_group_does_not_starve_others():
    refs = [mkref(f"g1_{i}", "read_file", "d1") for i in range(25)]  # 300 pairs -> capped at 200
    refs += [mkref(f"g2_{i}", "list_users", "d2") for i in range(4)]  # 6 pairs
    refs += [mkref(f"g4_{i}", "delete_nodes", "d4") for i in range(4)]  # 6 pairs, distinct name

    found, stats = analyze_conflicts(refs, max_pairs=0)
    agt201 = [c for c in found if c.rule == "AGT201"]
    by_name = {}
    for c in agt201:
        by_name.setdefault(c.a.tool.name, []).append(c)
    assert len(by_name["read_file"]) == MAX_PER_GROUP
    assert len(by_name["list_users"]) == 6
    assert len(by_name["delete_nodes"]) == 6
    assert stats.group_output_truncated is True
    assert stats.truncated_groups == 1
    assert stats.status == "partial"


def test_c04_agt202_large_group_is_bounded_and_distinct_from_agt201():
    names = []
    for v in ("read", "Read", "READ"):
        for n in ("file", "File", "FILE"):
            for sep in ("_", "-", ".", " "):
                names.append(v + sep + n)
                names.append(n + sep + v)
    names = list(dict.fromkeys(names))  # 72 distinct raw names, one signature
    assert len(names) == 72
    refs = [mkref(f"s{i}", nm, "unique desc") for i, nm in enumerate(names)]
    found, stats = analyze_conflicts(refs, max_pairs=0)
    assert sum(1 for c in found if c.rule == "AGT202") == MAX_PER_GROUP
    assert sum(1 for c in found if c.rule == "AGT201") == 0  # all raw names differ
    assert stats.group_output_truncated is True


def test_c05_cross_client_agt204_does_not_starve_agt201():
    # 21 Cursor servers (210 intra-Cursor pairs -> AGT201, capped at 200) and
    # 10 Codex servers (21*10 = 210 cross-client pairs -> AGT204, capped at 200).
    # Both rules get their own 200 allowance inside one name group.
    refs = [mkref(f"cur{i}", "read_file", "d", client="Cursor") for i in range(21)]
    refs += [mkref(f"cod{i}", "read_file", "d", client="Codex CLI") for i in range(10)]
    found, _stats = analyze_conflicts(refs, max_pairs=0)
    agt201 = [c for c in found if c.rule == "AGT201"]
    agt204 = [c for c in found if c.rule == "AGT204"]
    assert len(agt201) == MAX_PER_GROUP
    assert len(agt204) == MAX_PER_GROUP
    assert all(c.severity.value == "error" for c in agt201)
    assert all(c.severity.value == "info" for c in agt204)


def test_c06_c07_c08_capped_agt201_does_not_resurface_as_agt202_or_agt203():
    refs = [mkref(f"s{i}", "read_file", DESC_DOC) for i in range(25)]
    found, _stats = analyze_conflicts(refs, max_pairs=1000)
    assert [c.rule for c in found].count("AGT201") == MAX_PER_GROUP
    assert [c.rule for c in found].count("AGT202") == 0
    assert [c.rule for c in found].count("AGT203") == 0


def test_c09_exactly_limit_without_more_is_not_truncated():
    # Every emitted finding is unique (distinct servers). Group A: 20 servers at
    # user scope; group B: 5 servers at project scope (same server_name "fs").
    # Cross A<->B pairs are scope-shadowed (AGT205 domain, skipped here); pairs
    # inside A and inside B are AGT201: C(20,2) + C(5,2) = 190 + 10 = 200 exactly.
    refs = [
        mkref(f"a{i}", "read_file", "d", client="Cursor", scope="user", server_name="fs")
        for i in range(20)
    ] + [
        mkref(f"b{i}", "read_file", "d", client="Cursor", scope="project", server_name="fs")
        for i in range(5)
    ]
    found, stats = analyze_conflicts(refs, max_pairs=0)
    assert sum(1 for c in found if c.rule == "AGT201") == MAX_PER_GROUP
    assert stats.group_output_truncated is False
    assert stats.truncated_groups == 0

    # Add one more server to B -> C(6,2)=15 -> 205 eligible pairs -> now truncated.
    refs.append(
        mkref("b5", "read_file", "d", client="Cursor", scope="project", server_name="fs")
    )
    found2, stats2 = analyze_conflicts(refs, max_pairs=0)
    assert sum(1 for c in found2 if c.rule == "AGT201") == MAX_PER_GROUP
    assert stats2.group_output_truncated is True
    assert stats2.truncated_groups == 1


# --------------------------------------------------------------------------- #
# D. Normalisation (D01-D10)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("na", "nb", "expect_agt202"),
    [
        ("a", "b", False),  # D01 different single-char names -> both empty sig -> no collision
        ("a", "a", False),  # exact same name is AGT201, never AGT202
        ("1", "2", False),  # D03 pure digits len<=1 dropped
        ("12", "12", False),  # same raw name -> AGT201 only
        ("_", "-", False),  # D04 punctuation -> empty sig
        ("中", "文", False),  # D05 distinct CJK chars -> non-empty distinct sigs
        ("中", "中", False),  # same raw CJK name -> AGT201 only
        ("readFile", "read_file", True),  # D07 camel vs snake -> AGT202
        ("ReadFile", "read_files", True),  # D08 PascalCase + plural
        ("read_files", "read_file", True),  # D09 plural
        ("read文件", "read文档", False),  # D10 mixed CJK/latin: different object token
    ],
)
def test_d_normalisation_matrix(na: str, nb: str, expect_agt202: bool):
    found = detect_conflicts([mkref("s1", na, "desc one"), mkref("s2", nb, "desc two")])
    assert ("AGT202" in {c.rule for c in found}) is expect_agt202
    # Exact same raw name on different servers must always produce AGT201 (never lost).
    if na == nb:
        assert "AGT201" in {c.rule for c in found}


# --------------------------------------------------------------------------- #
# F. Determinism (F01-F06)
# --------------------------------------------------------------------------- #


def _determinism_corpus() -> list[ToolRef]:
    refs: list[ToolRef] = []
    for i in range(30):
        refs.append(
            mkref(
                f"server{i % 6}",
                f"read_item_{i}",
                "Read a document from the workspace and return its contents." if i % 3 else "Read a document from storage and return its body.",
                client=("Cursor" if i % 7 == 0 else ""),
            )
        )
    refs += [mkref(f"dup{i}", "read_file", DESC_DOC) for i in range(6)]
    return refs


def _signature(found: list, stats) -> list:
    return (
        [
            (c.rule, c.a.qualified, c.b.qualified, round(c.similarity, 6), c.as_finding().fingerprint)
            for c in found
        ],
        stats.as_dict(),
    )


@pytest.mark.parametrize("seed", [0, 1, 7, 42, 999])
def test_f01_f03_input_permutations_produce_identical_results(seed):
    refs = _determinism_corpus()
    base = _signature(*analyze_conflicts(refs, max_pairs=50))
    shuffled = list(refs)
    random.Random(seed).shuffle(shuffled)
    assert _signature(*analyze_conflicts(shuffled, max_pairs=50)) == base


def test_f02_reversed_input_produces_identical_results():
    refs = _determinism_corpus()
    assert _signature(*analyze_conflicts(list(reversed(refs)), max_pairs=80)) == _signature(
        *analyze_conflicts(refs, max_pairs=80)
    )


def test_detect_conflicts_public_return_type_is_still_list():
    found = detect_conflicts([mkref("a", "read_file"), mkref("b", "read_file")])
    assert type(found) is list
    assert all(hasattr(c, "rule") and hasattr(c, "as_finding") for c in found)


def test_f05_equal_score_conflicts_have_stable_order():
    # Several exact-name groups and several same-score soft groups.
    refs = []
    for g, nm in enumerate(("read_file", "write_doc", "list_repo")):
        for s in range(4):
            refs.append(mkref(f"g{g}_s{s}", nm, DESC_DOC))
    for i in range(8):
        refs.append(mkref(f"s{i}", f"alpha_{i}_beta", DESC_DOC))
    base = _signature(*analyze_conflicts(refs, max_pairs=30))
    for seed in range(5):
        shuffled = list(refs)
        random.Random(100 + seed).shuffle(shuffled)
        assert _signature(*analyze_conflicts(shuffled, max_pairs=30)) == base


def test_f06_equal_frequency_tokens_budget_truncation_is_deterministic():
    # 12 distinct tokens, each shared by exactly 4 tools -> all postings lengths
    # tie at 4; budget is tiny so tie-break order decides what gets scored.
    refs = []
    for t in range(12):
        for k in range(4):
            refs.append(mkref(f"t{t}_s{k}", f"alpha{t}_beta{k}", DESC_DOC))
    base = _signature(*analyze_conflicts(refs, max_pairs=6))
    for seed in (3, 17, 99):
        shuffled = list(refs)
        random.Random(seed).shuffle(shuffled)
        assert _signature(*analyze_conflicts(shuffled, max_pairs=6)) == base


def test_empty_string_and_punctuation_names_do_not_crash_or_collide():
    found = detect_conflicts([mkref("a", "", "x"), mkref("b", "-", "y"), mkref("c", "__", "z")])
    assert [c for c in found if c.rule == "AGT202"] == []


def test_cross_client_normalised_names_are_agt204_not_agt202():
    found = detect_conflicts(
        [
            mkref("a", "readFiles", DESC_DOC, client="Cursor"),
            mkref("b", "read_files", DESC_DOC, client="Codex CLI"),
        ]
    )
    assert [c.rule for c in found] == ["AGT204"]


def test_f04_pythonhashseed_subprocesses_agree(tmp_path):
    """Run isolated subprocesses under three hash seeds and different shuffles."""
    runner = tmp_path / "det_runner.py"
    runner.write_text(
        "import json, random, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from agentcheckup.conflicts import ToolRef, analyze_conflicts\n"
        "from agentcheckup.models import Tool\n"
        "desc = 'Read a document from the workspace and return its contents.'\n"
        "refs = [ToolRef(server=f's{i % 5}', tool=Tool.from_raw({'name': f'read_item_{i}', 'description': desc if i % 2 else 'Read a document and return text.'}), client=('Cursor' if i % 7 == 0 else '')) for i in range(40)]\n"
        "refs += [ToolRef(server=f'd{i}', tool=Tool.from_raw({'name': 'read_file', 'description': desc})) for i in range(8)]\n"
        "random.Random(int(sys.argv[2])).shuffle(refs)\n"
        "found, stats = analyze_conflicts(refs, max_pairs=40)\n"
        "out = [[c.rule, c.a.qualified, c.b.qualified, c.similarity, c.as_finding().fingerprint] for c in found]\n"
        "print(json.dumps([out, stats.as_dict()], sort_keys=True))\n",
        encoding="utf-8",
    )

    outputs = set()
    for seed, shuffle_seed in (("0", 1), ("1", 2), ("42", 3), ("12345", 1)):
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = seed
        env["PYTHONPATH"] = str(ROOT / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # Explicitly pin every home/config variable to temp dirs inside tmp_path.
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "CODEX_HOME"):
            env[key] = str(tmp_path / key.lower())
        proc = subprocess.run(
            [sys.executable, str(runner), str(ROOT / "src"), str(shuffle_seed)],
            env=env,
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        outputs.add(proc.stdout.strip())

    assert len(outputs) == 1, f"results differed across hash seeds/orders: {len(outputs)} variants"
