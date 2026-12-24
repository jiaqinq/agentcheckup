"""Round-2 P1-3: real candidate-generation work is indexed and budgeted.

Assertions use deterministic operation counters (candidate visits, bucket
visits, scorings, emitted findings, skipped candidates) rather than fragile
wall-clock thresholds. Wall-clock/RSS performance matrices live in
scripts/perf_matrix.py and the external Round-2 performance evidence.
"""

from __future__ import annotations

import random

import pytest

from agentcheckup import conflicts as C
from agentcheckup.conflicts import MAX_PER_GROUP, ToolRef, analyze_conflicts
from agentcheckup.models import Tool

DESC = "Read a document from the workspace and return its contents."


def ref(server: str, name: str, desc: str = DESC, client: str = "", scope: str = "", server_name: str = "") -> ToolRef:
    return ToolRef(
        server=server,
        tool=Tool.from_raw({"name": name, "description": desc, "inputSchema": {"type": "object"}}),
        client=client,
        scope=scope,
        server_name=server_name,
    )


# A. Shared token, every tool in a different known client (and distinct server).
@pytest.mark.parametrize("n", [500, 1000, 2000, 4000, 8000])
def test_a_disjoint_clients_do_not_scan_unrelated_buckets(n):
    refs = [ref(f"s{i}", f"alpha{i}_sharedtok", client=f"Client{i:05d}") for i in range(n)]
    _found, stats = analyze_conflicts(refs, max_pairs=1)
    assert stats.soft_pairs_scored == 0
    assert stats.soft_analysis_truncated is False
    assert stats.status == "complete"
    # Unrelated client buckets are never expanded: work is O(n) index build, ~0 pair visits.
    assert stats.soft_candidate_visits <= n // 4
    assert stats.soft_bucket_visits <= n // 4


# B. Shared token, all tools on the same server -> no cross-server pairs.
@pytest.mark.parametrize("n", [500, 2000, 8000])
def test_b_same_server_shared_token_has_no_cross_server_work(n):
    refs = [ref("only_server", f"alpha_{i}_sharedtok") for i in range(n)]
    found, stats = analyze_conflicts(refs, max_pairs=10)
    assert found == []
    assert stats.soft_pairs_scored == 0
    assert stats.soft_candidate_visits == 0
    assert stats.soft_analysis_truncated is False


# C. All tools have the exact same name.
def test_c_all_tools_identical_name_bounded_by_group_cap():
    refs = [ref(f"s{i}", "read_file") for i in range(3000)]
    found, stats = analyze_conflicts(refs, max_pairs=20)
    assert sum(1 for c in found if c.rule == "AGT201") == MAX_PER_GROUP
    assert stats.group_output_truncated is True
    assert stats.status == "partial"
    assert stats.soft_candidate_visits <= stats.soft_work_budget


# D. All tools share the same schema/description overlap -> scoring budget governs.
def test_d_same_schema_overlaps_hit_scoring_budget_not_work_budget():
    refs = [ref(f"s{i}", f"read_item_{i}", desc=DESC) for i in range(400)]
    found, stats = analyze_conflicts(refs, max_pairs=50)
    assert stats.soft_pairs_scored == 50
    assert stats.soft_truncation_reason == "scoring_budget"
    assert stats.soft_analysis_truncated is True
    assert stats.status == "partial"
    assert stats.soft_candidate_visits <= stats.soft_work_budget


# E. Mixed known clients and unknown clients: compatibility respected and deterministic.
def test_e_known_and_unknown_clients_mixed_compatibility_and_determinism():
    refs = [
        ref("cur1", "alpha_x", DESC, client="Cursor"),
        ref("cur2", "beta_x", DESC, client="Cursor"),
        ref("cod1", "gamma_x", DESC, client="Codex CLI"),
        ref("unk1", "delta_x", DESC, client=""),
        ref("unk2", "epsilon_x", DESC, client=""),
    ]
    base_found, base_stats = analyze_conflicts(refs, max_pairs=100)
    for seed in range(10):
        shuffled = list(refs)
        random.Random(seed).shuffle(shuffled)
        found, stats = analyze_conflicts(shuffled, max_pairs=100)
        assert [(c.rule, c.a.qualified, c.b.qualified) for c in found] == [
            (c.rule, c.a.qualified, c.b.qualified) for c in base_found
        ]
        assert stats.as_dict() == base_stats.as_dict()

    by_q = {r.qualified: r for r in refs}
    for c in base_found:
        if c.rule != "AGT203":
            continue
        ra, rb = by_q[c.a.qualified], by_q[c.b.qualified]
        ca = ra.clients or ({ra.client} if ra.client else frozenset())
        cb = rb.clients or ({rb.client} if rb.client else frozenset())
        assert not ca or not cb or (ca & cb), (ra.client, rb.client)


# F. Many repeated names and duplicate candidates across multiple shared tokens.
def test_f_duplicate_candidates_scored_once_and_counters_consistent():
    refs = [
        ref(f"s{i}", f"read_file_doc_{i % 4}", DESC) for i in range(80)
    ] + [ref("dup1", "read_file_doc_0", DESC), ref("dup2", "read_file_doc_0", DESC)]
    _found, stats = analyze_conflicts(refs, max_pairs=500)
    assert stats.soft_pairs_scored <= 500
    assert stats.soft_pairs_scored <= stats.soft_unique_candidates
    assert stats.soft_candidate_visits >= stats.soft_unique_candidates
    assert stats.soft_skipped_candidates <= stats.soft_candidate_visits


# G. Multiple rules' per-group finding caps reached independently.
def test_g_multiple_rule_caps_saturate_without_unbounded_scan():
    refs = []
    # One exact-name group with many Cursor and many Codex servers -> AGT201 + AGT204.
    refs += [ref(f"cur{i}", "read_file", "d1", client="Cursor") for i in range(30)]
    refs += [ref(f"cod{i}", "read_file", "d1", client="Codex CLI") for i in range(30)]
    # Normalised group with many distinct spellings of same signature -> AGT202.
    names = []
    for v in ("read", "Read", "READ"):
        for n in ("file", "File"):
            for sep in ("_", "-", ".", " "):
                names.extend([v + sep + n, n + sep + v])
    names = list(dict.fromkeys(names))
    refs += [ref(f"n{i}", nm, "other") for i, nm in enumerate(names) if i >= 2]

    found, stats = analyze_conflicts(refs, max_pairs=10)
    by_rule: dict[str, int] = {}
    for c in found:
        by_rule[c.rule] = by_rule.get(c.rule, 0) + 1
    assert by_rule.get("AGT201", 0) == MAX_PER_GROUP
    assert by_rule.get("AGT204", 0) == MAX_PER_GROUP
    assert by_rule.get("AGT202", 0) == MAX_PER_GROUP
    assert stats.group_output_truncated is True
    assert stats.soft_candidate_visits <= stats.soft_work_budget
    assert stats.soft_pairs_scored <= 10


# Additional structural checks from P1-3 items 3, 6, 7, 8.
def test_norm_phase_same_server_buckets_do_not_spin_quadratically():
    # 6000 tools across 2 raw spellings on ONE server, plus one unrelated server.
    refs = [ref("s1", "read_file" if i % 2 == 0 else "read_files", "d") for i in range(6000)]
    refs.append(ref("s2", "unrelated_alpha", "d"))
    found, stats = analyze_conflicts(refs, max_pairs=0)
    assert found == []  # same-server pairs never collide; s2 name doesn't match
    assert stats.group_output_truncated is False


def test_work_budget_exhaustion_reason_and_metrics():
    refs = [ref(f"s{i}", "read_file", "d") for i in range(120)]
    _found, stats = analyze_conflicts(refs, max_pairs=1)
    assert stats.soft_truncation_reason == "work_budget"
    assert stats.soft_analysis_truncated is True
    assert stats.soft_candidate_visits <= stats.soft_work_budget
    assert stats.soft_skipped_candidates > 0
    assert stats.soft_findings_emitted <= stats.soft_pairs_scored


def test_exact_budget_fit_without_remaining_candidate_is_not_truncated():
    # Two cross-server pairs sharing distinct rare tokens -> exactly 2 soft candidates.
    # Note: DESC tokens are shared too, so pass explicit token-only names without DESC overlap.
    refs = [
        ref("a1", "zx1_qy1", DESC), ref("b1", "zx1_wk1", DESC),
        ref("a2", "zx2_qy2", DESC), ref("b2", "zx2_wk2", DESC),
    ]
    _found, stats = analyze_conflicts(refs, max_pairs=2)
    assert stats.soft_pairs_scored == 2
    assert stats.soft_analysis_truncated is False
    assert stats.soft_truncation_reason == ""


def test_multi_client_toolref_clients_field_works_directly():
    a = ToolRef(
        server="shared", tool=Tool.from_raw({"name": "read_file", "description": DESC}),
        client="Codex CLI", clients=frozenset({"Codex CLI", "Cursor"}),
    )
    b = ToolRef(
        server="extra", tool=Tool.from_raw({"name": "read_file", "description": DESC}),
        client="Cursor", clients=frozenset({"Cursor"}),
    )
    c = ToolRef(
        server="other", tool=Tool.from_raw({"name": "read_file", "description": DESC}),
        client="Codex CLI", clients=frozenset({"Codex CLI"}),
    )
    found = C.detect_conflicts([a, b, c])
    rules = [x.rule for x in found]
    # a and b overlap on Cursor -> AGT201; a and c overlap on Codex CLI -> AGT201;
    # b (Cursor only) and c (Codex only) are disjoint -> AGT204 info.
    assert rules.count("AGT201") == 2 and rules.count("AGT204") == 1
