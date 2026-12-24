# Detecting MCP tool name conflicts across servers

**Short answer:** two MCP servers can expose the same tool name. A client that
loads both has to decide what to do about it, and that decision is made by the
client, not by you. `agentcheckup` reads your configs, starts the servers, and
reports every name that appears twice — before your agent runs into it.

```bash
pip install agentcheckup
agentcheckup
```

## What a conflict actually is

Each MCP server publishes a tool list with `tools/list`. Nothing in the protocol
makes those names unique *across* servers — the specification scopes uniqueness to
a single server and explicitly notes that aggregating clients "**MAY** encounter
naming collisions" and "**SHOULD** implement a disambiguation strategy".

So when `files` exposes `read_file` and `git` also exposes `read_file`, both are
valid servers doing valid things. The problem only exists in the client, which
receives one flat list and has to pick.

What the client does about it varies:

- keep the first and drop the second,
- keep the last and drop the first,
- prefix or namespace them,
- show both and let the model choose by description.

The specification does not mandate any of these. `agentcheckup` therefore reports
the collision rather than promising a particular outcome — an earlier version of
this project claimed "the client keeps one and the other is unreachable", which
was a guess dressed up as a fact.

## Five kinds, five rule ids

| Rule | Severity | Condition |
|---|---|---|
| `AGT201` | error | Byte-identical names in two servers of the **same client** (or unknown client) |
| `AGT202` | warning | Raw names differ but normalise to the **same non-empty token set** |
| `AGT203` | warning | Different names with a shared name token and overlapping descriptions, in the **same client** (or unknown client) |
| `AGT204` | info | Same or normalised-equal name, but in **different clients** |
| `AGT205` | info | Same server name at **two scopes** of one client |

`AGT204` exists because Cursor and Codex never load each other's config. The same
name in both is not an unreachable duplicate, and reporting it as one is a false
positive on the most common multi-client setup. For the same reason, since 0.11.0
`AGT203` never fires across two *known, different* clients — soft overlap between
Codex and Cursor never reaches a single model. When either client label is unknown,
we stay conservative and check.

`AGT205` covers the other near-miss: a user-level and a project-level config of the
*same* client, both declaring `filesystem`. Claude Code documents its order
(Local > Project > User) and the losing entry is dropped before the manifest is
built, so what is left is a note saying which one won. Cursor and VS Code read both
files but document no rule for a duplicate name; that stays a note too, because
guessing would either hide a collision or invent one.

## How names are normalised

`readFiles`, `read_files`, `read-files` and `Read.Files` are four spellings of the
same tool, and a model reading a flat list will treat them as the same thing.

```
readFiles   -> {read, file}      camelCase split, acronym runs included
read_files  -> {read, file}      separators are token boundaries
Read.Files  -> {read, file}      case folded, dots split
parseHTML   -> {parse, html}     not {p, a, r, s, e, h, t, m, l}
```

Chinese names are tokenised as character bigrams, because there are no spaces to
split on and a real segmenter would be a runtime dependency:

```
读取文件 -> {读取, 取文, 文件}
```

Without that, every Chinese tool name produced an empty token set and two Chinese
tools could never be compared at all — it failed silently, which is the worst way
to fail.

Single-character Latin/digit names (`a`, `x`, `1`) are dropped by the `len(w) > 1`
token filter, so their normalised token set is empty. An **empty** signature never
triggers `AGT202` (`a` and `b` are not the same name, even though both normalise to
nothing). Identical spellings like `a` and `a` on two servers are still `AGT201`.

## How descriptions are compared

Token-set Jaccard similarity, no embeddings and no model:

```
name_sim = J(name_tokens(a), name_tokens(b))
desc_sim = J(tokens(a.description), tokens(b.description))
blended  = 0.45 * name_sim + 0.55 * desc_sim
```

A pair is a soft-conflict candidate only when it is cross-server, client-compatible
(same known client, or at least one client unknown), not scope-shadowed, and its
raw names and non-empty signatures differ (otherwise it belongs to `AGT201` or
`AGT202`). It is flagged `AGT203` when the two names share at least one token
**and** either `desc_sim >= 0.65` or `blended >= 0.55`.

The shared-token requirement is what keeps `search_repositories` and
`search_documents` apart. Note it is literally "shares a token", not grammatical
head-noun extraction (`read_file` and `write_file` share `file`); description
overlap on top is what keeps most opposite-verb pairs apart. A 0.11.0 evaluation
compared last-token matching and a verb-opposite guard against this rule on the
44-pair benchmark plus a separate synthetic set: last-token matching cut recall
on the original set from 1.000 to 0.900, and the verb-opposite guard added no
measured gain, so the similarity formula itself was left unchanged.

## Bounded work, output caps and completeness

Large manifests must not turn into quadratic CPU or memory bills:

- **Soft scoring budget** (`--max-soft-pairs`, default 60,000) caps the number of
  actual `AGT203` similarity scorings. Invalid pairs (cross-client, same-server,
  already covered by `AGT201`/`AGT202`/scope rules) never consume this budget.
  `0` disables soft scoring while keeping `AGT201`/`AGT202`/`AGT204`; negative
  values are rejected.
- **Work budget** (`max(8 * max_pairs, 4096)`) bounds the *generation* of
  candidates, not just their scoring: it counts both expanded target buckets
  (`soft_bucket_visits`) and inner pair positions (`soft_candidate_visits`),
  including pairs skipped by dedupe or by phase-1/2/scope ownership, and therefore
  bounds `seen` memory (`soft_unique_candidates`). Hitting it sets
  `soft_analysis_truncated` with `soft_truncation_reason: "work_budget"`; running
  out of scorings sets `"scoring_budget"`. The two are reported separately so a
  reader can tell "we stopped scoring" from "we stopped looking".
- **Client-compatible index.** Postings are grouped per known client and per
  server, plus unknown-ownership buckets. A tool owned by known clients only
  visits buckets of those clients and of unknown owners; an unknown-owner tool
  visits all server buckets. Mutually disjoint clients therefore perform **zero**
  bucket/pair scans instead of iterating every other client's bucket and skipping
  it before accounting. Measured with `scripts/perf_matrix.py --suite round2`
  (scenario A, `--max-pairs 1`, Python 3.12.7 / Windows): 500 tools 0.0098 s →
  0.0026 s, 4,000 0.502 s → 0.029 s, 8,000 2.094 s → 0.063 s, with 0 scorings and
  `status: complete` in both trees (there is genuinely nothing comparable).
  Findings counts in every other client-compatibility scenario are identical before/after, so
  no valid candidate was dropped to buy speed; the extra index costs ~10–35 % time
  and ~30 % traced memory on those scenarios.
- **Per-group output limit** (`MAX_PER_GROUP = 200`) applies per rule per group,
  independently for `AGT201` and cross-client `AGT204` (and for `AGT202` and
  `AGT204` in normalised groups). One huge collision group cannot starve other
  groups, cross-client `info` cannot starve same-client `error`, and capped
  `AGT201` pairs never reappear as `AGT202` or `AGT203`. Both pair iterators walk
  server slices structurally, so same-server pairs are skipped at bucket level
  rather than spun over inside a quadratic inner loop, and a saturated group stops
  enumeration instead of scanning the rest of the Cartesian product.
- **Determinism.** Refs are canonically ordered and equal-frequency tokens are
  tie-broken by token text, so the same tools under the same budget give the same
  findings and order across input permutations and `PYTHONHASHSEED` values.
  Changing the budget or the input tools changes results, as expected.
- **Completeness is separate from coverage.** `conflict_analysis.status` in JSON
  (and `runs[0].properties.conflictAnalysis` in SARIF, plus concise lines in text)
  reports `complete`, `partial`, `disabled` or `not_applicable`. It never
  fabricates a finding, changes the score or alters default exit codes; baselines
  never suppress it. `--require-complete` (exit 1 on incomplete analysis, exit 2
  with `--no-spawn`/`--dry-run`) is available for strict CI jobs.
- **Config completeness is a third axis.** `configs_requested`, `configs_loaded`,
  `configs_failed` and `config_diagnostics` describe whether the config *files*
  could be read at all; server coverage only counts servers from readable files.
  `--require-complete` fails on a config read failure even with `--fail-on never`,
  and an incomplete audit prints `Grade X (provisional)` plus `Result: INCOMPLETE`
  instead of `No findings. Ship it.` JSON adds `analysis_complete`, `provisional`
  and `completeness_reasons`; SARIF adds `analysisComplete`, `provisional`,
  `configsRequested`, `configsLoaded`, `configsFailed`, `configDiagnostics`.

## Shared physical servers across clients

One launch spec declared by several clients is one physical server with several
owners. Scope resolution runs per client on the declarations first, then identical
launch specs are merged, keeping every client label (`ServerConfig.clients` →
`ToolRef.clients`). Context is decided by client-set intersection:

| owners of A | owners of B | same name → |
|---|---|---|
| `{Codex CLI, Cursor}` | `{Cursor}` | `AGT201` (error) — they meet in Cursor |
| `{Codex CLI, Cursor}` | `{Cursor, Windsurf}` | `AGT201` — intersection non-empty |
| `{Codex CLI}` | `{Cursor}` | `AGT204` (info) — disjoint |
| `{}` (unknown) | anything | conservative: treated as possibly shared |

The physical server is probed once, never conflicts with itself, and the result is
identical for every input permutation and `PYTHONHASHSEED`. Launch identity is
exact and case-sensitive (`args` and `url` are **not** lowercased) and includes
`cwd`; env/header values are compared in-process only and never rendered.

## What it will not do

- It does not predict which tool your model will pick. Similarity is a property of
  the text, not a probability of a model's choice. No such experiment exists in
  this project.
- It does not understand synonyms. `fetch` and `retrieve` are different tokens and
  will not match.
- It does not detect resource conflicts (two tools writing the same file).
- It is a heuristic. The thresholds are hand-tuned against a labelled set, not
  derived from theory.

## How accurate is it

44 hand-labelled tool pairs — 20 that should be flagged, 24 that should not:

| | |
|---|---|
| precision | 0.952 |
| recall | 1.000 |

The labels are the author's, and the single disagreement is a pair where the
detector is arguably right. Reproduce with `python scripts/benchmark.py`.

A separate **synthetic** regression fixture
(`tests/fixtures/conflict_regression_synthetic.json`, every entry marked
`synthetic: true`) covers multi-client context, short names, CJK/mixed names,
normalisation and near-misses. It is constructed, not sampled from production
users; run `python scripts/benchmark.py --suite synthetic` or `--suite all`.
Multi-client context cases and pairwise similarity cases are reported as
separate subsets so context filtering and text similarity are not conflated.

## See also

- [Rule reference](rules.md) — every rule, with the reasoning
- [Configuration auditing](mcp-configuration-auditing.md) — the other half of the tool
- [Repository](https://github.com/jiaqinq/agentcheckup) · [PyPI](https://pypi.org/project/agentcheckup/)
