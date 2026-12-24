"""Measure conflict detection against labelled sets of tool pairs.

Two suites are provided:

- ``original`` (default): the original 44 hand-labelled pairs, labels unchanged.
- ``synthetic``: an independent synthetic regression set covering client
  context, normalisation, short names, CJK/mixed names and hard near-misses.
  Every entry is marked ``synthetic: true`` — it is constructed, not sampled
  from production users.

    python scripts/benchmark.py                      # original only (unchanged)
    python scripts/benchmark.py --suite synthetic
    python scripts/benchmark.py --suite all --json

Labels are the author's, not users'. The criterion applied to each pair:
"would a maintainer reasonably consider these two tools confusable by a model
choosing from one flat list?" A pair is positive when a user picking the wrong
one would get a materially different result (or, for exact/normalised pairs,
when two tools in one client's list collide by name).

For the synthetic suite a pair is predicted positive only when a warning or
error rule fires (AGT201/AGT202/AGT203), so informational AGT204/AGT205 notes do
not count as runtime conflicts. Multi-client context cases and pure pairwise
similarity cases are also reported separately so the two are never conflated.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agentcheckup.conflicts import ToolRef, detect_conflicts  # noqa: E402
from agentcheckup.models import Severity, Tool  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "collision_benchmark.json"
SYNTHETIC_FIXTURE = ROOT / "tests" / "fixtures" / "conflict_regression_synthetic.json"


def to_ref(side: dict) -> ToolRef:
    tool = Tool.from_raw(
        {
            "name": side["name"],
            "description": side["description"],
            "inputSchema": {
                "type": "object",
                "properties": {"path": {"type": "string", "pattern": "^.*$"}},
                "additionalProperties": False,
            },
        }
    )
    return ToolRef(
        server=side["server"],
        tool=tool,
        client=side.get("client", ""),
        scope=side.get("scope", ""),
        server_name=side.get("server_name", ""),
    )


def load_cases(suite: str) -> list[dict]:
    if suite == "original":
        return json.loads(FIXTURE.read_text(encoding="utf-8"))
    if suite == "synthetic":
        return json.loads(SYNTHETIC_FIXTURE.read_text(encoding="utf-8"))
    if suite == "all":
        return load_cases("original") + load_cases("synthetic")
    raise ValueError(f"unknown benchmark suite: {suite!r}")


def is_context_case(case: dict) -> bool:
    return case.get("category") == "cross_client_context"


def _predicted(found: list, suite_mode: str) -> bool:
    if suite_mode == "original":
        return bool(found)
    return any(c.severity in (Severity.WARNING, Severity.ERROR) for c in found)


def evaluate(
    cases: list[dict],
    detect: Callable[..., list] | None = None,
    *,
    suite_mode: str = "original",
) -> dict:
    """Compute TP/FP/TN/FN, P/R/F1 and ID lists for one set of cases."""
    detect = detect or detect_conflicts
    tp = fp = tn = fn = 0
    false_positives: list[str] = []
    false_negatives: list[str] = []
    fp_rules: dict[str, str] = {}

    for case in cases:
        found = detect([to_ref(case["a"]), to_ref(case["b"])])
        predicted = _predicted(found, suite_mode)
        actual = bool(case["conflict"])

        if predicted and actual:
            tp += 1
        elif predicted and not actual:
            fp += 1
            false_positives.append(case["id"])
            fp_rules[case["id"]] = ",".join(sorted({c.rule for c in found}))
        elif not predicted and actual:
            fn += 1
            false_negatives.append(case["id"])
        else:
            tn += 1

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    total = tp + fp + tn + fn
    return {
        "pairs": total,
        "positives": tp + fn,
        "negatives": tn + fp,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "accuracy": round((tp + tn) / total, 3) if total else 0.0,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "fp_rules": fp_rules,
    }


def _print_suite(title: str, metrics: dict, cases: list[dict]) -> None:
    print(f"=== {title} ===")
    print(f"pairs       {metrics['pairs']}")
    print(f"positives   {metrics['positives']}")
    print(f"negatives   {metrics['negatives']}")
    print()
    print(f"true  pos   {metrics['tp']}")
    print(f"false pos   {metrics['fp']}")
    print(f"true  neg   {metrics['tn']}")
    print(f"false neg   {metrics['fn']}")
    print()
    print(f"precision   {metrics['precision']:.3f}")
    print(f"recall      {metrics['recall']:.3f}")
    print(f"f1          {metrics['f1']:.3f}")
    print(f"accuracy    {metrics['accuracy']:.3f}")

    by_id = {c["id"]: c for c in cases}
    if metrics["false_positives"]:
        print("\nfalse positives")
        for cid in metrics["false_positives"]:
            rules = metrics["fp_rules"].get(cid, "")
            print(f"  {cid}  {rules}  {by_id[cid].get('why', '')}")
    if metrics["false_negatives"]:
        print("\nfalse negatives")
        for cid in metrics["false_negatives"]:
            print(f"  {cid}  missed  {by_id[cid].get('why', '')}")
    print()


def run_suite(suite: str) -> dict:
    if suite == "all":
        payload: dict[str, dict] = {}
        for name in ("original", "synthetic"):
            payload[name] = evaluate(load_cases(name), suite_mode=name)
        combined = load_cases("all")
        payload["combined_warning_error"] = evaluate(combined, suite_mode="synthetic")
        pairwise = [c for c in combined if not is_context_case(c)]
        context = [c for c in combined if is_context_case(c)]
        payload["pairwise_similarity_only"] = evaluate(pairwise, suite_mode="synthetic")
        payload["multiclient_context_only"] = evaluate(context, suite_mode="synthetic")
        return payload
    return {suite: evaluate(load_cases(suite), suite_mode=suite)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--suite", choices=("original", "synthetic", "all"), default="original"
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    args = parser.parse_args(argv)

    payload = run_suite(args.suite)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    all_cases = load_cases("all")
    if args.suite == "original":
        _print_suite("original hand-labelled suite", payload["original"], all_cases)
    else:
        for name, metrics in payload.items():
            _print_suite(f"{name} (synthetic fixtures)", metrics, all_cases)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
