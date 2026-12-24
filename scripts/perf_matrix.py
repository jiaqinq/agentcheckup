"""Bounded performance/memory comparison across synthetic conflict scenarios.

Compares one or more source trees (e.g. a pre-change snapshot vs current src/)
on 8 synthetic scenarios and several tool counts, without ever touching real
configs, starting MCP servers or making network requests.

Safety model for unbounded baselines:
  - Every (src, scenario, size) cell runs in its own subprocess.
  - Parent enforces a wall-clock timeout AND an RSS cap (Windows ctypes
    GetProcessMemoryInfo; on other platforms the timeout alone applies) and
    terminates only that child process when a limit is exceeded.
  - A cell that is aborted is recorded as ``aborted`` with the reason and the
    elapsed time/RSS at that point. Missing numbers are never invented.

Measurement model:
  - Timing pass runs WITHOUT tracemalloc (median of up to 3 runs; 1 run if a
    single run takes >8s so a pathological baseline is not run needlessly).
  - Memory pass runs separately with tracemalloc. Reported MiB is peak *Python
    allocations traced by tracemalloc*, NOT process RSS.

Usage:
  python scripts/perf_matrix.py --src before=.sandbox/orig_src --src after=src --out perf.json
  python scripts/perf_matrix.py --src current=src --sizes 50,200,1000
"""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path

SCENARIOS = (
    "scattered",
    "common_tokens",
    "single_server_similar",
    "multi_client",
    "exact_same_name",
    "normalised_same",
    "many_huge_groups",
    "planted_few_real",
)

#: Round-2 work-budget scenarios (A-G from the independent review).
R2_SCENARIOS = (
    "r2_a_disjoint_clients",
    "r2_b_same_server_shared_token",
    "r2_c_all_same_name",
    "r2_d_same_schema",
    "r2_e_mixed_clients",
    "r2_f_duplicate_candidates",
    "r2_g_rule_caps",
)

# Consonant-vowel syllables for mostly disjoint synthetic names.
SYL = [
    "ba", "be", "bi", "bo", "bu", "da", "de", "di", "do", "du", "fa", "fe", "fi",
    "fo", "fu", "ga", "ge", "gi", "go", "gu", "ha", "he", "hi", "ho", "hu", "ja",
]


def _ref(conflicts_mod, tool_cls, server, name, desc, client="", scope="", server_name=""):
    t = tool_cls.from_raw({"name": name, "description": desc, "inputSchema": {"type": "object"}})
    return conflicts_mod.ToolRef(
        server=server, tool=t, client=client, scope=scope, server_name=server_name
    )


def build_refs(name: str, n: int):
    """Build (refs, planted_expected_pairs) deterministically with seed 42."""
    import agentcheckup.conflicts as C
    from agentcheckup.models import Tool

    rng = random.Random(42)
    refs = []
    planted = []

    if name == "scattered":
        # 3 syllables from 26 -> 17,576 unique triples, low token overlap.
        seen_names = set()
        i = 0
        while len(refs) < n:
            s1, s2, s3 = rng.choice(SYL), rng.choice(SYL), rng.choice(SYL)
            nm = f"{s1}_{s2}_{s3}"
            if nm in seen_names:
                i += 1
                continue
            seen_names.add(nm)
            refs.append(_ref(C, Tool, f"s{i % 40}", nm, f"Operate on {s1}{s2}{s3} entity."))
            i += 1

    elif name == "common_tokens":
        for i in range(n):
            refs.append(
                _ref(
                    C,
                    Tool,
                    f"s{i % 25}",
                    f"search_data_process_{i // 10 + 1000}",
                    "Search data and process records from the index.",
                )
            )

    elif name == "single_server_similar":
        for i in range(n):
            refs.append(
                _ref(
                    C,
                    Tool,
                    "solo",
                    f"read_doc_{i // 10 + 1000}",
                    "Read a document and return its contents.",
                )
            )

    elif name == "multi_client":
        clients = ["Cursor", "Codex CLI", "Claude Code", "Windsurf", "Cline"]
        verbs = ["read", "fetch", "get", "load", "query"]
        for i in range(n):
            cl = clients[i % len(clients)]
            v = verbs[i % len(verbs)]
            refs.append(
                _ref(
                    C,
                    Tool,
                    f"s{i % 25}",
                    f"{v}_document_{i % 100}",
                    "Read a document from the workspace and return its contents.",
                    client=cl,
                )
            )

    elif name == "exact_same_name":
        descs = [
            "Read a file from disk.",
            "Read a file from the filesystem.",
            "Read file contents.",
            "Open and read a file.",
        ]
        for i in range(n):
            refs.append(_ref(C, Tool, f"s{i}", "read_file", descs[i % len(descs)]))

    elif name == "normalised_same":
        names = []
        for v in ("read", "Read", "READ"):
            for n_ in ("file", "File", "FILE"):
                for sep in ("_", "-", ".", " "):
                    names.append(v + sep + n_)
                    names.append(n_ + sep + v)
        names = list(dict.fromkeys(names))  # 72 distinct spellings, 1 signature
        for i in range(n):
            refs.append(_ref(C, Tool, f"s{i}", names[i % len(names)], "Do a thing."))

    elif name == "many_huge_groups":
        # Independent exact-name groups of 25 distinct servers each (300 pairs each).
        for i in range(n):
            g = i // 25
            refs.append(_ref(C, Tool, f"s{i}", f"grp{g}_shared_tool", f"Desc {g}."))

    elif name == "planted_few_real":
        for i in range(max(0, n - 20)):
            s1, s2, s3 = rng.choice(SYL), rng.choice(SYL), rng.choice(SYL)
            nm = f"{s1}{s2}{s3}_{i}"
            refs.append(_ref(C, Tool, f"s{i % 40}", nm, f"Unique task {s1} {s2}."))
        for p in range(10):
            nm = f"planted_shared_tool_{p * 10}"
            a = _ref(C, Tool, f"plant_a_{p}", nm, "Read a shared record.")
            b = _ref(C, Tool, f"plant_b_{p}", nm, "Read a shared record.")
            refs.extend([a, b])
            planted.append((a.qualified, b.qualified))

    # --- Round-2 work-budget scenarios (deterministic, no rng needed) ------- #
    elif name == "r2_a_disjoint_clients":
        # Shared name token, every tool in its own known client AND own server:
        # zero client-compatible pairs exist, so scoring must be 0 and the
        # candidate generator must not scan unrelated buckets quadratically.
        for i in range(n):
            refs.append(
                _ref(C, Tool, f"s{i}", f"alpha{i}_sharedtok",
                     "Read a document from the workspace and return its contents.",
                     client=f"Client{i:05d}")
            )

    elif name == "r2_b_same_server_shared_token":
        for i in range(n):
            refs.append(
                _ref(C, Tool, "only_server", f"alpha_{i}_sharedtok",
                     "Read a document from the workspace and return its contents.")
            )

    elif name == "r2_c_all_same_name":
        for i in range(n):
            refs.append(_ref(C, Tool, f"s{i}", "read_file", f"Description variant {i % 7}."))

    elif name == "r2_d_same_schema":
        # Identical schema AND description; names share a token so soft scoring
        # is exercised and the scoring budget (not the work budget) binds.
        for i in range(n):
            refs.append(
                _ref(C, Tool, f"s{i}", f"read_item_{i}",
                     "Read a document from the workspace and return its contents.")
            )

    elif name == "r2_e_mixed_clients":
        clients = ["Cursor", "Codex CLI", ""]
        for i in range(n):
            refs.append(
                _ref(C, Tool, f"s{i}", f"read_item_{i}",
                     "Read a document from the workspace and return its contents.",
                     client=clients[i % 3])
            )

    elif name == "r2_f_duplicate_candidates":
        # Few distinct names repeated across many servers and many shared tokens:
        # heavy duplicate-candidate traffic through the `seen` dedupe path.
        for i in range(n):
            refs.append(
                _ref(C, Tool, f"s{i}", f"read_file_doc_{i % 4}",
                     "Read a document from the workspace and return its contents.")
            )

    elif name == "r2_g_rule_caps":
        # Exact-name group split across two clients (AGT201 + AGT204 caps) plus a
        # normalised group (AGT202 cap): each rule saturates independently.
        half = n // 2
        for i in range(half):
            refs.append(_ref(C, Tool, f"cur{i}", "read_file", "d1", client="Cursor"))
        for i in range(n - half):
            refs.append(_ref(C, Tool, f"cod{i}", "read_file", "d1", client="Codex CLI"))
        names = []
        for v in ("read", "Read", "READ"):
            for nm in ("file", "File"):
                for sep in ("_", "-", ".", " "):
                    names.extend([v + sep + nm, nm + sep + v])
        names = list(dict.fromkeys(names))
        for i in range(min(n, 200)):
            refs.append(_ref(C, Tool, f"norm{i}", names[i % len(names)], "other"))
    else:
        raise ValueError(f"unknown scenario {name!r}")

    return refs, planted


def run_child(src: str, scenario: str, size: int, max_pairs: int) -> int:
    """Child entry point: prints flushed timing JSON, then memory JSON."""
    src_path = Path(src).resolve()
    sys.path.insert(0, str(src_path))

    import agentcheckup.conflicts as C  # noqa: E402

    assert str(Path(C.__file__).resolve()).startswith(str(src_path)), C.__file__

    # Count real is_ambiguous calls on every implementation.
    calls = [0]
    real_is_amb = C.is_ambiguous

    def counting_is_amb(a, b, threshold=0.55):
        calls[0] += 1
        return real_is_amb(a, b, threshold=threshold)

    def one_run():
        refs, planted = build_refs(scenario, size)
        calls[0] = 0
        start = time.perf_counter()
        if hasattr(C, "analyze_conflicts"):
            found, stats = C.analyze_conflicts(refs, max_pairs=max_pairs)
            stats_dict = stats.as_dict()
        else:
            found = C.detect_conflicts(refs, max_pairs=max_pairs)
            stats_dict = {}
        elapsed = time.perf_counter() - start
        return found, elapsed, calls[0], planted, stats_dict

    C.is_ambiguous = counting_is_amb
    timings: list[float] = []
    first = one_run()
    timings.append(first[1])
    if first[1] < 8.0:
        for _ in range(2):
            timings.append(one_run()[1])

    found, _, scored, planted, stats_dict = first
    rule_counts = Counter(c.rule for c in found)
    planted_found = sum(
        1
        for qa, qb in planted
        if any(
            (c.a.qualified == qa and c.b.qualified == qb)
            or (c.a.qualified == qb and c.b.qualified == qa)
            for c in found
            if c.rule == "AGT201"
        )
    )
    groups = {c.a.tool.name for c in found if c.rule in ("AGT201", "AGT202")}
    agt201_per_name = Counter(c.a.tool.name for c in found if c.rule == "AGT201")
    agt201_at_cap = sum(1 for count in agt201_per_name.values() if count >= 200)

    timing_payload = {
        "status": "ok_timing",
        "scenario": scenario,
        "size": size,
        "median_s": round(statistics.median(timings), 4),
        "reps": len(timings),
        "wall_times_s": [round(t, 4) for t in timings],
        "soft_scored": scored,
        "findings": len(found),
        "rules": dict(sorted(rule_counts.items())),
        "conflict_groups_emitted": len(groups),
        "agt201_groups_at_cap": agt201_at_cap,
        "planted_expected": len(planted),
        "planted_found": planted_found,
        "worker_peak_rss_mib_after_timing": round(_self_peak_rss_bytes() / 1048576, 2),
        "truncation_known": hasattr(C, "analyze_conflicts"),
        "analysis_status": stats_dict.get("status"),
        "soft_analysis_truncated": stats_dict.get("soft_analysis_truncated"),
        "soft_truncation_reason": stats_dict.get("soft_truncation_reason"),
        "soft_pair_budget": stats_dict.get("soft_pair_budget"),
        "soft_pairs_scored": stats_dict.get("soft_pairs_scored"),
        "soft_work_budget": stats_dict.get("soft_work_budget"),
        "soft_bucket_visits": stats_dict.get("soft_bucket_visits"),
        "soft_candidate_visits": stats_dict.get("soft_candidate_visits"),
        "soft_unique_candidates": stats_dict.get("soft_unique_candidates"),
        "soft_skipped_candidates": stats_dict.get("soft_skipped_candidates"),
        "soft_findings_emitted": stats_dict.get("soft_findings_emitted"),
        "group_output_truncated": stats_dict.get("group_output_truncated"),
        "truncated_groups": stats_dict.get("truncated_groups"),
    }
    print("PERF_TIMING=" + json.dumps(timing_payload), flush=True)

    # Memory pass (tracemalloc measures Python allocations only, not RSS).
    C.is_ambiguous = real_is_amb
    tracemalloc.start()
    t0 = time.perf_counter()
    mem_found = C.detect_conflicts(build_refs(scenario, size)[0], max_pairs=max_pairs)
    mem_s = time.perf_counter() - t0
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    mem_payload = {
        "status": "ok_memory",
        "tracemalloc_peak_mib": round(peak / 1048576, 2),
        "tracemalloc_s": round(mem_s, 4),
        "memory_findings_match": len(mem_found) == len(found),
        "worker_peak_rss_mib_after_memory": round(_self_peak_rss_bytes() / 1048576, 2),
    }
    print("PERF_MEMORY=" + json.dumps(mem_payload), flush=True)
    return 0


# -- Windows RSS watchdog helpers ------------------------------------------ #
# On Windows a .venv launcher process spawns the real interpreter as a child
# process. Measuring only Popen.pid would measure the 8 MiB launcher stub, so we
# sum WorkingSetSize across the whole process family AND have the worker report
# its own kernel-tracked PeakWorkingSetSize.


def _pmc_type():
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    return PMC


def _self_peak_rss_bytes() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes

    pmc_t = _pmc_type()
    c = pmc_t()
    c.cb = ctypes.sizeof(c)
    psapi = ctypes.windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(pmc_t), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    if psapi.GetProcessMemoryInfo(wintypes.HANDLE(-1), ctypes.byref(c), c.cb):
        return int(c.PeakWorkingSetSize)
    return 0


def _process_start_time_100ns(pid: int) -> int | None:
    """Process creation time as Windows FILETIME ticks, or None if exited."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        created, exit_t, k_t, u_t = (
            wintypes.FILETIME(),
            wintypes.FILETIME(),
            wintypes.FILETIME(),
            wintypes.FILETIME(),
        )
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exit_t),
            ctypes.byref(k_t), ctypes.byref(u_t),
        ):
            return None
        return (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
    finally:
        kernel32.CloseHandle(handle)


def _descendant_pids(root_pid: int, min_start_100ns: int | None = None) -> list[int]:
    if sys.platform != "win32":
        return [root_pid]
    import ctypes
    from ctypes import wintypes

    class PE32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PE32)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PE32)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return [root_pid]
    pairs: list[tuple[int, int]] = []
    try:
        pe = PE32()
        pe.dwSize = ctypes.sizeof(PE32)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                pairs.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID)))
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(snap)

    found = {root_pid}
    changed = True
    while changed:
        changed = False
        for pid, ppid in pairs:
            if ppid in found and pid not in found:
                found.add(pid)
                changed = True
    result_pids = sorted(found)
    if min_start_100ns is not None:
        result_pids = [
            pid
            for pid in result_pids
            if (st := _process_start_time_100ns(pid)) is not None and st >= min_start_100ns
        ]
    return result_pids


def _process_rss_bytes(pid: int) -> int | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    pmc_t = _pmc_type()
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(pmc_t),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        c = pmc_t()
        c.cb = ctypes.sizeof(c)
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(c), c.cb)
        return int(c.WorkingSetSize) if ok else None
    finally:
        kernel32.CloseHandle(handle)


def run_cell(
    src: str,
    scenario: str,
    size: int,
    *,
    max_pairs: int,
    timeout_s: float,
    rss_limit_mib: float,
    env: dict[str, str],
) -> dict:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child",
        "--src",
        src,
        "--scenario",
        scenario,
        "--size",
        str(size),
        "--max-pairs",
        str(max_pairs),
    ]
    t_launch_wall = time.time()
    # Convert wall clock to FILETIME (100ns intervals since 1601-01-01 UTC).
    min_start_100ns = int((t_launch_wall + 11644473600) * 10_000_000) - 2_000_000
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(Path(__file__).resolve().parent.parent),
    )
    t0 = time.perf_counter()
    peak_rss = 0
    abort_reason: str | None = None

    while True:
        rc = proc.poll()
        if rc is None and sys.platform == "win32":
            family = _descendant_pids(proc.pid, min_start_100ns)
            rss_sum = sum(
                r or 0 for r in (_process_rss_bytes(x) for x in family)
            )
            rss = rss_sum or None
        else:
            rss = _process_rss_bytes(proc.pid)
        if rss is not None:
            peak_rss = max(peak_rss, rss)
        if rc is not None:
            break
        elapsed = time.perf_counter() - t0
        if rss is not None and rss > rss_limit_mib * 1048576:
            abort_reason = f"rss_limit ({rss / 1048576:.0f} MiB > {rss_limit_mib:.0f} MiB)"
            proc.kill()
            break
        if elapsed > timeout_s:
            abort_reason = f"timeout ({elapsed:.1f}s > {timeout_s:.0f}s)"
            proc.kill()
            break
        time.sleep(0.05)

    out, err = proc.communicate(timeout=10)
    elapsed = time.perf_counter() - t0

    result: dict = {
        "reason": abort_reason or (None if proc.returncode == 0 else err.strip()[-300:]),
        "child_total_s": round(elapsed, 3),
        "peak_child_rss_mib_observed": round(peak_rss / 1048576, 2) if peak_rss else None,
        "timing_completed": False,
        "memory_completed": False,
    }
    for line in out.splitlines():
        if line.startswith("PERF_TIMING="):
            timing = json.loads(line.split("=", 1)[1])
            timing.pop("status", None)
            result.update(timing)
            result["timing_completed"] = True
        elif line.startswith("PERF_MEMORY="):
            mem = json.loads(line.split("=", 1)[1])
            mem.pop("status", None)
            result.update(mem)
            result["memory_completed"] = True

    if abort_reason:
        result["status"] = "partial_aborted" if result["timing_completed"] else "aborted"
    else:
        result["status"] = "ok" if proc.returncode == 0 else "error"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--src", action="append", help="label=path (repeatable)")
    parser.add_argument("--scenario")
    parser.add_argument("--size", type=int)
    parser.add_argument("--sizes", default="50,200,1000,5000,10000")
    parser.add_argument("--scenarios", default=",".join(SCENARIOS))
    parser.add_argument(
        "--suite",
        choices=("round1", "round2", "all"),
        default="round1",
        help="round1 = original 8 scenarios; round2 = work-budget scenarios A-G; all = both.",
    )
    parser.add_argument("--max-pairs", type=int, default=60_000)
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--rss-limit-mib", type=float, default=1024.0)
    parser.add_argument("--out")
    args = parser.parse_args(argv)

    if args.child:
        return run_child(args.src[0], args.scenario or "scattered", args.size or 50, args.max_pairs)

    if not args.src:
        parser.error("provide at least one --src label=path")

    srcs = [item.split("=", 1) if "=" in item else (Path(item).name, item) for item in args.src]
    sizes = [int(s) for s in args.sizes.split(",") if s]
    default_scenarios = {
        "round1": SCENARIOS,
        "round2": R2_SCENARIOS,
        "all": SCENARIOS + R2_SCENARIOS,
    }[args.suite]
    if args.scenarios == ",".join(SCENARIOS):
        scenarios = list(default_scenarios)
    else:
        scenarios = [s for s in args.scenarios.split(",") if s]

    # Pin child environment to sandbox home/config paths so nothing user-level is read.
    sb_root = Path.cwd() / ".sandbox" / "perf-home"
    env = dict(os.environ)
    for key, sub in (
        ("HOME", "home"),
        ("USERPROFILE", "home"),
        ("APPDATA", "appdata"),
        ("LOCALAPPDATA", "localappdata"),
        ("XDG_CONFIG_HOME", "xdg"),
        ("CODEX_HOME", "codex"),
    ):
        d = sb_root / sub
        d.mkdir(parents=True, exist_ok=True)
        env[key] = str(d)
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTHONPATH", None)

    import platform

    git_head = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip() or "unknown"
    meta = {
        "git_commit": git_head,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "max_pairs": args.max_pairs,
        "suite": args.suite,
        "scenarios": scenarios,
        "sizes": sizes,
        "timeout_s": args.timeout,
        "rss_limit_mib": args.rss_limit_mib,
        "memory_note": "tracemalloc_peak_mib is traced Python allocations, not process RSS.",
    }

    results: dict[str, dict] = {label: {} for label, _ in srcs}
    for scenario in scenarios:
        for size in sizes:
            for label, src in srcs:
                cell = run_cell(
                    src,
                    scenario,
                    size,
                    max_pairs=args.max_pairs,
                    timeout_s=args.timeout,
                    rss_limit_mib=args.rss_limit_mib,
                    env=env,
                )
                results[label][f"{scenario}:{size}"] = cell
                state = cell["status"]
                t = f"{cell['median_s']:.3f}s" if "median_s" in cell else "-"
                m = f"{cell['tracemalloc_peak_mib']}MiB" if "tracemalloc_peak_mib" in cell else "-"
                f = cell.get("findings", "-")
                print(
                    f"{label:8} {scenario:23} n={size:<5} {state:8} t={t:>8} mem={m:>9} findings={f} {cell.get('reason') or ''}",
                    flush=True,
                )
                if args.out:
                    Path(args.out).write_text(
                        json.dumps({"meta": meta, "results": results}, indent=2),
                        encoding="utf-8",
                    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
