"""Cross-server tool conflict detection.

This is the reason the tool exists. Every other scanner looks at one server at a
time; nobody asks what happens when five servers are loaded at once and three of
them expose something called ``search``.

Two servers cannot see each other. The model can, and it has no way to know that
``github.search`` and ``docs.search`` are different things - it gets a flat list
of 47 tools and picks by description similarity. When two descriptions overlap,
selection becomes a coin flip that looks like model flakiness.

No dependencies: similarity is token-set Jaccard over normalised text. An
embedding would be better, but it would also mean a model download, a network
call, or a 200MB wheel - and then the linter stops working on a plane.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any

from .models import Finding, Severity, Tool

#: Words that carry no discriminating signal in a tool description.
STOPWORDS = frozenset(
    {
        "a", "an", "the", "this", "that", "these", "those",
        "is", "are", "was", "were", "be", "been", "being",
        "and", "or", "but", "if", "then", "than", "so", "as",
        "at", "by", "for", "from", "in", "into", "of", "on", "to", "with",
        "it", "its", "you", "your", "we", "our", "they", "them", "their",
        "he", "she", "his", "her",
        "can", "could", "may", "might", "must", "shall", "should", "will", "would",
        "do", "does", "did", "done",
        "make", "makes", "made", "use", "uses", "used", "using",
        "tool", "tools", "function", "functions", "call", "calls", "called",
        "return", "returns", "returned", "value", "values", "result", "results",
        "given", "specify", "specified", "provide", "provides",
    }
)

WORD = re.compile(r"[a-z0-9]+")

#: CJK ideographs, extension A included. Matched per character because Chinese
#: has no word delimiters and a real segmenter would be a dependency.
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")

#: Word boundary inside camelCase and PascalCase, including acronym runs:
#: ``readFiles`` -> ``read Files``, ``parseHTML`` -> ``parse HTML``.
#: Without this, ``readFiles`` was a single token and could never match
#: ``read_files`` — two spellings of the same tool looked unrelated.
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


@dataclass(frozen=True)
class ToolRef:
    """A tool plus the server it came from."""

    server: str
    tool: Tool
    #: Which client declared the server. Two clients never load each other's
    #: config, so a name clash across them is not a runtime collision.
    client: str = ""
    #: Which scope within that client: user, project, local. A clash across
    #: scopes is a shadowing rule, not necessarily a collision.
    scope: str = ""
    #: The name as written in the config. ``server`` is the instance key
    #: (``filesystem#2``), which is not what shadowing compares.
    server_name: str = ""
    #: All known clients whose runtime loads this physical server. Used for
    #: client-context intersection when one physical server is shared by
    #: several clients (after launch-spec deduplication). Defaults to empty so
    #: positional construction and existing ``client=...`` callers keep working.
    clients: frozenset[str] = frozenset()

    @property
    def qualified(self) -> str:
        return f"{self.server}/{self.tool.name}"


@dataclass(frozen=True)
class Conflict:
    rule: str
    severity: Severity
    a: ToolRef
    b: ToolRef
    similarity: float
    message: str
    hint: str

    def as_finding(self) -> Finding:
        return Finding(
            rule=self.rule,
            severity=self.severity,
            message=self.message,
            tool=f"{self.a.qualified} <-> {self.b.qualified}",
            hint=self.hint,
            where=f"similarity={self.similarity:.2f}",
        )


def _stem(word: str) -> str:
    """Crude English plural stripping.

    Deliberately not a real stemmer: `read_files` and `read_file` must collapse
    to the same token, and that is the only job. A full Porter stemmer would be
    a dependency for no benefit.
    """
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _cjk_tokens(text: str) -> set[str]:
    """Character bigrams over every CJK run.

    Chinese has no spaces, so ``WORD`` returns nothing and two Chinese tools
    would look like two empty sets — silently, which is the worst outcome. A real
    segmenter is a dependency; character bigrams are the standard cheap
    substitute: 读取文件 -> 读取, 取文, 文件.

    A single-character run is kept whole, so 读 still matches 读.
    """
    out: set[str] = set()
    for run in CJK.findall(text):
        if len(run) == 1:
            out.add(run)
        else:
            out.update(run[i : i + 2] for i in range(len(run) - 1))
    return out


#: Per-audit tokenisation caches. Active only inside ``analyze_conflicts`` so
#: soft scoring never re-tokenises the same name or description for each of its
#: neighbours. Frozen sets are immutable, so internal callers share them without
#: copying. Size is bounded by distinct strings in one audit and freed on exit —
#: no unbounded global ``lru_cache`` survives between audits.
_NAME_CACHE: ContextVar[dict[str, frozenset[str]] | None] = ContextVar(
    "agentcheckup_name_token_cache", default=None
)
_DESC_CACHE: ContextVar[dict[str, frozenset[str]] | None] = ContextVar(
    "agentcheckup_desc_token_cache", default=None
)


@contextmanager
def _audit_token_cache() -> Iterator[None]:
    t1 = _NAME_CACHE.set({})
    t2 = _DESC_CACHE.set({})
    try:
        yield
    finally:
        _NAME_CACHE.reset(t1)
        _DESC_CACHE.reset(t2)


def _tokens_frozen(text: str) -> frozenset[str]:
    cache = _DESC_CACHE.get()
    if cache is not None and text in cache:
        return cache[text]
    latin = {
        _stem(w)
        for w in WORD.findall(text.lower())
        if w not in STOPWORDS and len(w) > 1
    }
    out = frozenset(latin | _cjk_tokens(text))
    if cache is not None:
        cache[text] = out
    return out


def tokens(text: str) -> set[str]:
    """Lowercase word set, stopwords removed, crude plural stemming, plus CJK."""
    return set(_tokens_frozen(text))


def jaccard(a: set[str] | frozenset[str], b: set[str] | frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union)


def _name_tokens_frozen(name: str) -> frozenset[str]:
    cache = _NAME_CACHE.get()
    if cache is not None and name in cache:
        return cache[name]
    spaced = CAMEL.sub(" ", name)
    latin = {_stem(w) for w in WORD.findall(spaced.lower()) if len(w) > 1}
    out = frozenset(latin | _cjk_tokens(name))
    if cache is not None:
        cache[name] = out
    return out


def name_tokens(name: str) -> set[str]:
    return set(_name_tokens_frozen(name))


def similarity(a: ToolRef, b: ToolRef) -> float:
    """Blend name and description overlap.

    Name overlap matters more when it is exact, because that is a hard
    collision rather than a soft one.
    """
    name_sim = jaccard(_name_tokens_frozen(a.tool.name), _name_tokens_frozen(b.tool.name))
    desc_sim = jaccard(_tokens_frozen(a.tool.description), _tokens_frozen(b.tool.description))
    return round(0.45 * name_sim + 0.55 * desc_sim, 3)


def is_ambiguous(a: ToolRef, b: ToolRef, threshold: float = 0.55) -> tuple[bool, float]:
    """Heuristic: decide whether two tools may be confusable to a model.

    Two signals, either is sufficient (and only when the names share a token):

    - the descriptions overlap heavily (>= 0.65) and the names share at least
      one token: the model reads the description, so this is the primary signal;
    - the blended score clears ``threshold``.

    Sharing any name token (not strictly a grammatical head noun) is the guard
    that keeps ``search_repositories`` and ``search_documents`` apart in the
    benchmark. It is a lexical heuristic, not a proof that two tools do the
    same thing.
    """
    na = _name_tokens_frozen(a.tool.name)
    nb = _name_tokens_frozen(b.tool.name)
    name_sim = jaccard(na, nb)
    desc_sim = jaccard(_tokens_frozen(a.tool.description), _tokens_frozen(b.tool.description))
    blended = round(0.45 * name_sim + 0.55 * desc_sim, 3)

    if not _same_object(a, b):
        return False, blended
    return (desc_sim >= 0.65 or blended >= threshold), blended


def _same_object(a: ToolRef, b: ToolRef) -> bool:
    """True when the two names share at least one normalised token.

    Despite the historical name this is a shared-token test, not a syntactic
    object extractor: ``search_docs`` and ``search_code`` do not share a token
    here, while ``read_file`` and ``write_file`` do share ``file`` — which is why
    ``is_ambiguous`` still weights descriptions on top of it.
    """
    ta = _name_tokens_frozen(a.tool.name)
    tb = _name_tokens_frozen(b.tool.name)
    return bool(ta & tb)


#: Cap on findings emitted for ONE rule inside ONE conflict group. Each group
#: and rule id has its own budget: a saturated group never starves another group,
#: and cross-client AGT204 INFO never consumes AGT201/AGT202's allowance.
MAX_PER_GROUP = 200

#: Soft-phase work guard: maximum number of distinct index pairs examined
#: (including ones skipped before scoring) is max(budget * SOFT_WORK_PER_SCORE,
#: MIN_SOFT_WORK). This bounds CPU and the ``seen`` set when many candidates are
#: ineligible. Hitting the guard sets ``soft_analysis_truncated = True``.
SOFT_WORK_PER_SCORE = 8
MIN_SOFT_WORK = 4096

#: Safety valve on skipped pairs inside one collision group (e.g. scope-shadowed
#: pairs that never emit a finding). Reaching it marks the group truncated so we
#: never claim completeness we did not verify.
GROUP_WORK_LIMIT = MAX_PER_GROUP * 50


def _known_clients(ref: ToolRef) -> frozenset[str]:
    if ref.clients:
        return ref.clients if isinstance(ref.clients, frozenset) else frozenset(ref.clients)
    return frozenset({ref.client}) if ref.client else frozenset()


def _client_label(ref: ToolRef) -> str:
    labels = sorted(_known_clients(ref))
    return "/".join(labels) if labels else ref.client


def _different_clients(a: ToolRef, b: ToolRef) -> bool:
    """True when two tools can never be loaded together in one client.

    Ownership is a set of known clients: a physical server shared by Codex and
    Cursor belongs to both contexts, so it shares a context with a Cursor-only
    server (intersection non-empty -> NOT cross-client). Two sets are disjoint
    only when no client loads both servers. An empty known-client set means
    unknown ownership, which is conservatively treated as potentially shared
    (never as proof of a disjoint client).
    """
    ca, cb = _known_clients(a), _known_clients(b)
    return bool(ca) and bool(cb) and not (ca & cb)


def _different_scopes(a: ToolRef, b: ToolRef) -> bool:
    """True when one client defines the same server at two scopes.

    Claude Code's precedence is documented, so those pairs are resolved before
    this point. What reaches here is a client whose rule is not documented
    (Cursor, VS Code): one entry probably wins, but saying which would be a
    guess. That is a note, not an error.

    Only the *same server name* qualifies. Two different servers of one client
    at different scopes are both loaded and can genuinely collide, so they keep
    the normal rules.
    """
    same_server = bool(a.server_name) and a.server_name == b.server_name
    return (
        same_server
        and bool(a.client)
        and a.client == b.client
        and bool(a.scope)
        and bool(b.scope)
        and a.scope != b.scope
    )


@dataclass
class ConflictAnalysisStats:
    """What the conflict-analysis pass did — independent of server coverage.

    ``status`` values:
      - ``complete``: every comparable pair within budget limits was analysed
        and nothing was truncated by group output caps.
      - ``partial``: the soft scoring budget or candidate work guard ran out, or
        at least one conflict group hit its per-group output cap.
      - ``disabled``: soft analysis was switched off (``soft_enabled=False``,
        e.g. ``--no-spawn``) or the caller set ``max_pairs=0`` without other
        truncation. With ``--no-spawn`` no tools are read at all, so nothing is
        reported as complete.
      - ``not_applicable``: fewer than two servers supplied tools, so there are
        no cross-server pairs to compare (distinct from a server failure, which
        is reported by coverage and AGT105).
    """

    soft_analysis_enabled: bool = True
    soft_pair_budget: int = 60_000
    soft_pairs_scored: int = 0
    soft_analysis_truncated: bool = False
    group_output_truncated: bool = False
    truncated_groups: int = 0
    status: str = "complete"
    #: Real-work counters (all bounded and deterministic per ref multiset).
    soft_work_budget: int = 0
    soft_bucket_visits: int = 0
    soft_candidate_visits: int = 0
    soft_unique_candidates: int = 0
    soft_skipped_candidates: int = 0
    soft_findings_emitted: int = 0
    #: "", "scoring_budget" or "work_budget" (soft pass truncation cause).
    soft_truncation_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _SoftRun:
    """Mutable counters shared between _soft_candidates and its caller."""

    yielded: int = 0
    work_done: int = 0
    bucket_visits: int = 0
    candidate_visits: int = 0
    unique_candidates: int = 0
    skipped_candidates: int = 0
    truncated: bool = False
    reason: str = ""


def _canonical_refs(refs: list[ToolRef]) -> list[ToolRef]:
    """Sort refs by stable identity fields so input order cannot affect results.

    ``server`` is the instance key, so two different server instances never tie
    on ``(server, tool.name, ...)``; ties only occur between indistinguishable
    duplicate entries.
    """
    return sorted(
        refs,
        key=lambda r: (
            r.server,
            r.tool.name,
            r.client,
            r.scope,
            r.server_name,
            r.tool.description,
            tuple(sorted(r.clients)),
        ),
    )


def _server_slices(indices: list[int], servers: list[str]) -> list[list[int]]:
    """Group ascending canonical indices into contiguous slices per server."""
    slices: list[list[int]] = []
    for idx in indices:
        if not slices or servers[slices[-1][0]] != servers[idx]:
            slices.append([idx])
        else:
            slices[-1].append(idx)
    return slices


def _iter_group_pairs(indices: list[int], servers: list[str]):
    """Yield cross-server ``(i, j)`` pairs with ``i < j``, server-diverse first.

    Groups by server first so same-server pairs are never enumerated. Iterating
    adjacent server buckets first (delta = 1, then 2, ...) means the first N
    pairs touch many different servers rather than 200 pairs on server zero.
    """
    slices = _server_slices(indices, servers)
    n_slices = len(slices)
    if n_slices < 2:
        return
    for delta in range(1, n_slices):
        for start in range(0, n_slices - delta):
            left = slices[start]
            right = slices[start + delta]
            for i in left:
                for j in right:
                    yield i, j


def _iter_distinct_raw_cross_pairs(by_raw: dict[str, list[int]], servers: list[str]):
    """Yield cross-server pairs with ``i < j`` and distinct raw names.

    Iterates server slices structurally so pairs living on the same server are
    skipped at bucket level rather than spun over one by one inside an O(n^2)
    inner loop. Lazy: consumers that stop at their output cap stop enumeration.
    """
    raw_names = sorted(by_raw)
    n = len(raw_names)
    raw_servers: dict[str, list[tuple[str, list[int]]]] = {}
    for raw in raw_names:
        by_s: dict[str, list[int]] = {}
        for idx in by_raw[raw]:
            by_s.setdefault(servers[idx], []).append(idx)
        raw_servers[raw] = sorted(by_s.items(), key=lambda kv: kv[0])

    for a_pos in range(n):
        left = raw_servers[raw_names[a_pos]]
        for b_pos in range(a_pos + 1, n):
            right = raw_servers[raw_names[b_pos]]
            # Compute cross-server right buckets per left server once, so inner
            # loops never iterate same-server bucket pairs at all.
            for sa, members_a in left:
                compatible_right = [members for sb, members in right if sb != sa]
                for i in members_a:
                    for members_b in compatible_right:
                        for j in members_b:
                            yield (i, j) if i < j else (j, i)


def _soft_candidates(
    refs: list[ToolRef],
    budget: int,
    *,
    ntoks: list[frozenset[str]] | None = None,
    run: _SoftRun | None = None,
):
    """Yield cross-server, client-compatible soft candidates, rarest tokens first.

    Public ``max_pairs`` semantics are unchanged: ``budget`` caps **yielded
    valid candidates** (similarity scorings by the caller). ``budget == 0``
    yields nothing; ``budget < 0`` or non-int raises ``ValueError`` eagerly.

    Client-compatible index (no O(C^2) bucket combinations):
      For each token, postings are grouped by known client -> server, plus
      unknown-client buckets and all-server buckets. A tool with known client
      set ``ci`` only visits target buckets for clients in ``ci`` plus unknown
      buckets; an unknown-ownership tool visits all server buckets. Disjoint
      client sets therefore perform **zero** inner pair/bucket scans instead of
      scanning every other client's buckets and skipping before accounting.

    Work accounting and budgets:
      - ``bucket_visits``: cross-server target bucket lists actually expanded
        (non-empty after ``bisect_right``). Same-server buckets are skipped whole.
      - ``candidate_visits``: inner pair positions visited, including those
        skipped by ``seen`` deduplication, phase-1/2 ownership (same raw name or
        same non-empty signature), or scope-shadowing rules.
      - ``unique_candidates``: distinct ``(i, j)`` index pairs added to ``seen``.
      - ``skipped_candidates``: candidate visits that did not become yields
        (already-seen duplicates or filtered by the ownership rules above).
      The work budget ``w = max(budget * SOFT_WORK_PER_SCORE, MIN_SOFT_WORK)``
      bounds ``work_done = bucket_visits + candidate_visits`` (and therefore
      bounds ``len(seen)`` and ``unique_candidates``). Hitting it sets
      ``run.truncated=True, run.reason="work_budget"``. Finding a (budget+1)-th
      valid candidate via peek-one-ahead sets ``run.reason="scoring_budget"``
      without scoring it. Exact fits set neither flag.
    """
    if isinstance(budget, bool) or not isinstance(budget, int):
        raise ValueError(f"max_pairs must be an integer, got {budget!r}")
    if budget < 0:
        raise ValueError(f"max_pairs must be non-negative, got {budget}")

    tracker = run if run is not None else _SoftRun()

    def _generate():
        if budget == 0:
            return
        n = len(refs)
        if n < 2:
            return
        sigs = [frozenset(name_tokens(r.tool.name)) for r in refs] if ntoks is None else ntoks

        names = [r.tool.name for r in refs]
        ref_clients = [_known_clients(r) for r in refs]
        servers = [r.server for r in refs]

        # token -> member indices, all-server buckets, client buckets, unknown buckets
        token_members: dict[str, list[int]] = {}
        token_all: dict[str, dict[str, list[int]]] = {}
        token_by_client: dict[str, dict[str, dict[str, list[int]]]] = {}
        token_unknown: dict[str, dict[str, list[int]]] = {}

        for idx in range(n):
            server = servers[idx]
            rclients = ref_clients[idx]
            for token in sigs[idx]:
                token_members.setdefault(token, []).append(idx)
                token_all.setdefault(token, {}).setdefault(server, []).append(idx)
                if rclients:
                    c_map = token_by_client.setdefault(token, {})
                    for c in rclients:
                        c_map.setdefault(c, {}).setdefault(server, []).append(idx)
                else:
                    token_unknown.setdefault(token, {}).setdefault(server, []).append(idx)

        token_count = {token: len(members) for token, members in token_members.items()}
        work_limit = max(budget * SOFT_WORK_PER_SCORE, MIN_SOFT_WORK)

        seen: set[tuple[int, int]] = set()
        # Rarest tokens first; alphabetical tie-break keeps order deterministic.
        for token in sorted(token_count, key=lambda t: (token_count[t], t)):
            if token_count[token] < 2:
                continue

            all_targets = sorted(token_all[token].items(), key=lambda kv: kv[0])
            unknown_targets = sorted(token_unknown.get(token, {}).items(), key=lambda kv: kv[0])
            client_targets = {
                c: sorted(by_s.items(), key=lambda kv: kv[0])
                for c, by_s in token_by_client.get(token, {}).items()
            }

            for i in token_members[token]:
                ci = ref_clients[i]
                si = servers[i]
                sig_i = sigs[i]

                if ci:
                    target_groups = [client_targets[c] for c in sorted(ci) if c in client_targets]
                    target_groups.append(unknown_targets)
                else:
                    target_groups = [all_targets]

                for targets in target_groups:
                    for sk_j, members_j in targets:
                        if sk_j == si:
                            continue  # same physical server: skip bucket whole
                        pos = bisect_right(members_j, i)
                        if pos >= len(members_j):
                            continue
                        tracker.bucket_visits += 1
                        tracker.work_done += 1
                        if tracker.work_done > work_limit:
                            tracker.truncated = True
                            tracker.reason = "work_budget"
                            return

                        for k in range(pos, len(members_j)):
                            if tracker.work_done >= work_limit:
                                tracker.truncated = True
                                tracker.reason = "work_budget"
                                return
                            j = members_j[k]
                            tracker.candidate_visits += 1
                            tracker.work_done += 1

                            key = (i, j)
                            if key in seen:
                                tracker.skipped_candidates += 1
                                continue
                            seen.add(key)
                            tracker.unique_candidates += 1

                            # Pairs already owned by phases 1/2 or config-level
                            # scope rules never become soft conflicts.
                            if (
                                names[i] == names[j]
                                or (sig_i and sig_i == sigs[j])
                                or _different_scopes(refs[i], refs[j])
                            ):
                                tracker.skipped_candidates += 1
                                continue

                            if tracker.yielded >= budget:
                                # Found a (budget+1)-th valid candidate: real
                                # truncation, and we do not yield/score it.
                                tracker.truncated = True
                                tracker.reason = "scoring_budget"
                                return
                            tracker.yielded += 1
                            yield refs[i], refs[j]

    return _generate()


def analyze_conflicts(
    refs: list[ToolRef],
    *,
    threshold: float = 0.55,
    max_pairs: int = 60_000,
    soft_enabled: bool = True,
) -> tuple[list[Conflict], ConflictAnalysisStats]:
    """Run conflict detection and return ``(conflicts, stats)``.

    ``detect_conflicts`` is a thin wrapper returning only ``conflicts`` so its
    public signature and return type stay unchanged. Tokenisation caches are
    scoped to this single call (never global), so repeated names/descriptions
    are tokenised once per audit.

    Cost model (n = number of refs, b = max_pairs):
      - Canonical sorting: O(n log n).
      - Grouping by name and by non-empty signature: O(n) space and time.
      - Exact/normalised groups: bounded per group by MAX_PER_GROUP per rule,
        plus peek-one-ahead and GROUP_WORK_LIMIT skips. Total emitted findings
        and emitted-finding memory are bounded by O(G * MAX_PER_GROUP) where G
        is the number of active groups (a group of k tools emits at most
        min(C(k, 2), MAX_PER_GROUP) findings per rule).
      - Soft phase: inverted index O(total name tokens); candidate checks bounded
        by ``max(b * SOFT_WORK_PER_SCORE, MIN_SOFT_WORK)``; similarity scorings
        bounded by ``b``. ``seen`` holds at most that many index pairs.

    Results are deterministic for a given multiset of refs under the same
    budget, independent of input order and PYTHONHASHSEED (which pairs survive
    a small budget depends on the deterministic rarest-token order, not input
    permutation).
    """
    if isinstance(max_pairs, bool) or not isinstance(max_pairs, int):
        raise ValueError(f"max_pairs must be an integer, got {max_pairs!r}")
    if max_pairs < 0:
        raise ValueError(f"max_pairs must be non-negative, got {max_pairs}")
    with _audit_token_cache():
        return _analyze_conflicts(
            refs, threshold=threshold, max_pairs=max_pairs, soft_enabled=soft_enabled
        )


def _analyze_conflicts(
    refs: list[ToolRef],
    *,
    threshold: float,
    max_pairs: int,
    soft_enabled: bool,
) -> tuple[list[Conflict], ConflictAnalysisStats]:

    ordered = _canonical_refs(refs)
    servers = [r.server for r in ordered]

    name_cache: dict[str, frozenset[str]] = {}
    names: list[str] = []
    ntoks: list[frozenset[str]] = []
    for r in ordered:
        nm = r.tool.name
        sig = name_cache.get(nm)
        if sig is None:
            sig = frozenset(name_tokens(nm))
            name_cache[nm] = sig
        names.append(nm)
        ntoks.append(sig)

    soft_on = bool(soft_enabled and max_pairs > 0)
    stats = ConflictAnalysisStats(
        soft_analysis_enabled=soft_on,
        soft_pair_budget=max_pairs,
        soft_work_budget=max(max_pairs * SOFT_WORK_PER_SCORE, MIN_SOFT_WORK),
    )

    conflicts: list[Conflict] = []
    seen: set[tuple[str, str]] = set()

    def emit(
        rule: str,
        severity: Severity,
        a: ToolRef,
        b: ToolRef,
        similarity: float,
        message: str,
        hint: str,
    ) -> bool:
        key = (min(a.qualified, b.qualified), max(a.qualified, b.qualified))
        if key in seen:
            return False
        seen.add(key)
        conflicts.append(
            Conflict(
                rule=rule,
                severity=severity,
                a=a,
                b=b,
                similarity=similarity,
                message=message,
                hint=hint,
            )
        )
        return True

    def capped_group_loop(pairs, rules: tuple[str, ...], classify, *, norm_phase: bool = False):
        """Emit per-rule-capped findings for one group.

        Counts only successful unique emissions. Stops as soon as every active
        rule has emitted MAX_PER_GROUP items AND a further eligible pair was
        observed (or GROUP_WORK_LIMIT skips was hit, marked truncated).
        """
        counts = {rule: 0 for rule in rules}
        confirmed_full: set[str] = set()
        truncated = False
        skipped_work = 0

        for i, j in pairs:
            a, b = ordered[i], ordered[j]
            rule = classify(a, b)
            if rule is None:
                skipped_work += 1
                if skipped_work >= GROUP_WORK_LIMIT:
                    truncated = True
                    break
                continue
            if counts[rule] < MAX_PER_GROUP:
                if emit(
                    rule,
                    _RULE_SEVERITY[rule],
                    a,
                    b,
                    1.0,
                    *_rule_text(rule, a, b, norm_phase=norm_phase),
                ):
                    counts[rule] += 1
            elif rule not in confirmed_full:
                confirmed_full.add(rule)
                truncated = True

            if all(rule_name in confirmed_full for rule_name in rules):
                break

        if truncated:
            stats.group_output_truncated = True
            stats.truncated_groups += 1

    # --- 1. exact collision -------------------------------------------------
    by_name: dict[str, list[int]] = {}
    for idx, nm in enumerate(names):
        by_name.setdefault(nm, []).append(idx)

    def classify_exact(a: ToolRef, b: ToolRef) -> str | None:
        if _different_clients(a, b):
            return "AGT204"
        if _different_scopes(a, b):
            return None
        return "AGT201"

    for name in sorted(by_name):
        group = by_name[name]
        if len(group) < 2:
            continue
        rules = ["AGT201"]
        if len({c for i in group for c in _known_clients(ordered[i])}) >= 2:
            rules.append("AGT204")
        capped_group_loop(
            _iter_group_pairs(group, servers), tuple(rules), classify_exact
        )

    # --- 2. normalised collision -------------------------------------------
    # Empty signatures (e.g. single-character latin names `a` and `b`, or
    # punctuation like `_` and `-`) are NOT collisions — skip them entirely.
    by_signature: dict[frozenset[str], list[int]] = {}
    for idx, sig in enumerate(ntoks):
        if not sig:
            continue
        by_signature.setdefault(sig, []).append(idx)

    def classify_norm(a: ToolRef, b: ToolRef) -> str | None:
        if a.tool.name == b.tool.name:
            # Exact-name pairs belong to phase 1 only: even pairs beyond
            # MAX_PER_GROUP there must not resurface as AGT202.
            return None
        if _different_clients(a, b):
            return "AGT204"
        if _different_scopes(a, b):
            return None
        return "AGT202"

    for sig in sorted(by_signature, key=lambda s: tuple(sorted(s))):
        group = by_signature[sig]
        if len(group) < 2:
            continue
        by_raw: dict[str, list[int]] = {}
        for idx in group:
            by_raw.setdefault(names[idx], []).append(idx)
        if len(by_raw) < 2:
            # Every member has the exact same spelling: phase 1's business only.
            continue
        rules = ["AGT202"]
        if len({c for i in group for c in _known_clients(ordered[i])}) >= 2:
            rules.append("AGT204")
        capped_group_loop(
            _iter_distinct_raw_cross_pairs(by_raw, servers),
            tuple(rules),
            classify_norm,
            norm_phase=True,
        )

    # --- 3. capability overlap ---------------------------------------------
    run = _SoftRun()
    if soft_on:
        for a, b in _soft_candidates(ordered, max_pairs, ntoks=ntoks, run=run):
            flagged, score = is_ambiguous(a, b, threshold=threshold)
            stats.soft_pairs_scored += 1
            if not flagged:
                continue
            if emit(
                "AGT203",
                Severity.WARNING,
                a,
                b,
                score,
                f"'{a.qualified}' and '{b.qualified}' overlap ({score:.0%}); "
                "similar tool names and descriptions may make tool selection ambiguous.",
                "Add a disambiguation clause to both descriptions: "
                '"Use this only for X; use <other tool> for Y."',
            ):
                stats.soft_findings_emitted += 1
        stats.soft_analysis_truncated = run.truncated
        stats.soft_truncation_reason = run.reason
        stats.soft_bucket_visits = run.bucket_visits
        stats.soft_candidate_visits = run.candidate_visits
        stats.soft_unique_candidates = run.unique_candidates
        stats.soft_skipped_candidates = run.skipped_candidates

    # --- status -------------------------------------------------------------
    distinct_servers = len({r.server for r in ordered})
    if not soft_enabled:
        stats.status = "disabled"
    elif stats.soft_analysis_truncated or stats.group_output_truncated:
        stats.status = "partial"
    elif distinct_servers < 2:
        stats.status = "not_applicable"
    elif not soft_on:
        stats.status = "disabled"
    else:
        stats.status = "complete"

    ordered_conflicts = sorted(
        conflicts,
        key=lambda c: (
            -c.severity.rank,
            -c.similarity,
            c.rule,
            c.a.qualified,
            c.b.qualified,
            c.message,
        ),
    )
    return ordered_conflicts, stats


_RULE_SEVERITY = {
    "AGT201": Severity.ERROR,
    "AGT202": Severity.WARNING,
    "AGT204": Severity.INFO,
}

def _rule_text(
    rule: str, a: ToolRef, b: ToolRef, *, norm_phase: bool = False
) -> tuple[str, str]:
    if rule == "AGT201":
        return (
            f"Tool name '{a.tool.name}' is exposed by both "
            f"'{a.server}' and '{b.server}'.",
            "Two servers expose the same name and clients resolve that "
            "differently, so the same call can reach either one. Rename "
            "one, or use a gateway that prefixes.",
        )
    if rule == "AGT202":
        return (
            f"Tools '{a.qualified}' and '{b.qualified}' have the same "
            "name once normalised.",
            "Rename one so the model can tell them apart by name alone.",
        )
    # AGT204
    la, lb = _client_label(a), _client_label(b)
    if norm_phase:
        return (
            f"Tools '{a.qualified}' and '{b.qualified}' normalise to the "
            f"same name, but they live in '{la}' and '{lb}'.",
            "Separate clients never load each other's config.",
        )
    return (
        f"Tool name '{a.tool.name}' exists in both '{la}' and "
        f"'{lb}'. Separate clients, separate configs: they are "
        f"never loaded together.",
        "Only worth acting on if you use a proxy that merges clients.",
    )


def detect_conflicts(
    refs: list[ToolRef],
    *,
    threshold: float = 0.55,
    max_pairs: int = 60_000,
) -> list[Conflict]:
    """Find tool pairs across servers that an agent cannot reliably tell apart.

    Public return type stays ``list[Conflict]``; use ``analyze_conflicts`` when
    you also need ``ConflictAnalysisStats`` (scoring counts, truncation flags).
    Raises ``ValueError`` for negative ``max_pairs``.
    """
    conflicts, _stats = analyze_conflicts(
        refs, threshold=threshold, max_pairs=max_pairs
    )
    return conflicts


def lint_conflicts(
    refs: list[ToolRef], threshold: float = 0.55, max_pairs: int = 60_000
) -> list[Finding]:
    return [
        c.as_finding()
        for c in detect_conflicts(refs, threshold=threshold, max_pairs=max_pairs)
    ]
