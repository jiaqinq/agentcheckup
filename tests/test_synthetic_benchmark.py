"""Guard the synthetic regression benchmark and label integrity.

The synthetic fixtures are explicitly synthetic (constructed by the maintainer,
not production data). The original 44-pair fixture is checked to remain intact
alongside them.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import benchmark as B  # noqa: E402


def test_original_fixture_has_44_cases_and_unchanged_labels():
    original = B.load_cases("original")
    assert len(original) == 44
    assert sum(1 for c in original if c["conflict"]) == 20
    assert sum(1 for c in original if not c["conflict"]) == 24
    assert all("synthetic" not in c for c in original)


def test_synthetic_fixture_is_explicitly_labelled_and_disjoint():
    original_ids = {c["id"] for c in B.load_cases("original")}
    synthetic = B.load_cases("synthetic")
    assert len(synthetic) >= 30
    assert all(c.get("synthetic") is True for c in synthetic)
    ids = {c["id"] for c in synthetic}
    assert len(ids) == len(synthetic)
    assert not (ids & original_ids)

    positives = sum(1 for c in synthetic if c["conflict"])
    negatives = len(synthetic) - positives
    assert positives >= 10 and negatives >= 10


@pytest.mark.parametrize("suite_mode", ["original", "synthetic"])
def test_benchmark_suites_hold_precision_and_recall(suite_mode):
    cases = B.load_cases(suite_mode)
    metrics = B.evaluate(cases, suite_mode=suite_mode)
    assert metrics["precision"] >= 0.90, metrics
    assert metrics["recall"] >= 0.90, metrics


def test_synthetic_subsets_are_reported_separately():
    results = B.run_suite("all")
    ctx = results["multiclient_context_only"]
    assert ctx["pairs"] == 6
    assert ctx["false_positives"] == []  # cross-client context respected
    assert results["pairwise_similarity_only"]["false_positives"] == ["n17"]


def test_cli_benchmark_default_output_format_unchanged(capsys):
    code = B.main(["--suite", "original"])
    out = capsys.readouterr().out
    assert code == 0
    assert "pairs       44" in out
    assert "precision   0.952" in out
    assert "recall      1.000" in out
    assert "f1          0.976" in out
    assert "n17" in out
