# agentcheckup

**MCP tool conflict detector and config auditor for AI agents.** One command reads
the MCP configs you already have, starts the servers they declare, and tells you
where two of them collide — before your agent picks the wrong tool.

> **Not the npm package.** There is an unrelated `agentcheckup` on npm — Node.js,
> different author, different job (it inspects what each coding agent loads from a
> repository). This project is the **Python** package on PyPI:
> `pip install agentcheckup`. Running `npx agentcheckup` gets you the other one.

[![CI](https://github.com/jiaqinq/agentcheckup/actions/workflows/ci.yml/badge.svg)](https://github.com/jiaqinq/agentcheckup/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/agentcheckup.svg)](https://pypi.org/project/agentcheckup/)
[![Python](https://img.shields.io/pypi/pyversions/agentcheckup.svg)](https://pypi.org/project/agentcheckup/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

```bash
pip install agentcheckup
agentcheckup
```

```console
agentcheckup 0.11.0  |  2 server(s)  |  4 tool(s)  |  ~442 tokens per request
source: 1 config(s)
coverage: 2/2 server(s) inspected (100%), 0 unverified
conflict analysis: complete
soft comparisons: 0 / 60,000

  Grade B    Score  88/100   1 error

  CONFLICTS (1)
    AGT201  Tool name 'read_file' is exposed by both 'files' and 'git'.  [files/read_file <-> git/read_file]
            fix: Two servers expose the same name and clients resolve that differently, so the same call can reach either one. Rename one, or use a gateway that prefixes.


  Rule docs: https://github.com/jiaqinq/agentcheckup#rules
```

That output is from two mock servers committed under `tests/fixtures/`, not from a
user's machine — run `agentcheckup` yourself for your own numbers.

## What it does

| | |
|---|---|
| **Cross-server conflicts** | The same tool name in two servers (`AGT201`), the same name once normalised (`AGT202`), overlapping descriptions (`AGT203`), the same name in two *different clients* (`AGT204`), and the same server at two *scopes* of one client (`AGT205`). The last two are informational: neither is a collision you can fix by renaming a tool. |
| **MCP config risks** | Unpinned `npx`/`uvx` packages, plaintext credentials, filesystem servers rooted at a volume root, shell wrapping, permission-bypass flags, prompt injection hidden in tool descriptions. |
| **Tool-manifest overhead** | A rough token cost for the manifest your agent re-sends on every request. An estimate from the schemas, not a billed figure. |
| **Remote servers** | `url` servers are introspected over Streamable HTTP (JSON or SSE), not skipped, so their tools take part in conflict detection. See [remote MCP servers](docs/remote-mcp-servers.md). |
| **Bounded conflict analysis** | Soft scoring is capped by `--max-soft-pairs` (default 60,000 real scorings, not candidate tuples) and candidate generation by a separate work budget; each conflict group has its own per-rule 200-finding cap; cross-client soft overlap is not flagged; `conflict_analysis.status` reports `complete` / `partial` / `disabled` / `not_applicable` separately from server coverage, with explicit truncation reasons. |
| **CI integration** | `--format sarif`, `--fail-on`, `--min-score`, `--baseline`, `--require-complete`, and a GitHub Action. |

38 rules, zero runtime dependencies, Python 3.10+.

## Who it is for

People running **more than one MCP server** in Claude Desktop, Claude Code, Cursor,
Codex CLI, VS Code, Windsurf, Zed, Continue, Cline, Roo Code or Kilo Code — and who
have hit a moment where the agent called the wrong tool and nothing in the logs
explained why.

If you run a single server, there is nothing here for you: one server cannot
collide with itself.

## How it differs from an MCP protocol validator

A protocol validator checks whether a server speaks MCP correctly. This checks
whether the servers you *already have working* make sense together.

| | agentcheckup | Protocol validator |
|---|---|---|
| Scope | Many servers at once | One server |
| Question | "Can my agent tell these tools apart?" | "Does this server follow the spec?" |
| Output | Conflicts, config risk, token cost | Conformance failures |

It is not a substitute for the official conformance suite, and it does not attempt
to be.

## Documentation

| | |
|---|---|
| [Detecting MCP tool name conflicts](docs/mcp-tool-conflict-detection.md) | What a conflict is, the four rule ids, and the normalisation rules |
| [Auditing MCP server configuration](docs/mcp-configuration-auditing.md) | Every client it finds, the config rules, and what "audit" does not mean |
| [Remote MCP servers](docs/remote-mcp-servers.md) | Streamable HTTP, `headers`, and what is deliberately not supported |
| [Tool manifest token cost](docs/mcp-tool-manifest-token-cost.md) | How the estimate is produced, and why it is not a bill |
| [GitHub Action reference](docs/github-action.md) | Inputs, outputs, SARIF, auto-discovery in CI |
| [Rule reference](docs/rules.md) | All 38 rules with the reasoning behind each |
| [FAQ](docs/faq.md) | Direct answers, including what the tool does not do |


## Quick start

```bash
# See what would run, and change nothing
agentcheckup audit --dry-run

# Full audit: reads configs, starts servers, reports conflicts
agentcheckup
```

`--dry-run` prints the command line for every server that *would* be started and
exits without executing anything — credentials masked. `--no-spawn` goes further:
it audits the configuration and never starts anything, at the cost of no tool or
conflict findings. `agentcheckup` on its own starts the servers, because
`tools/list` is how a tool manifest is obtained.

## Why cross-server

Two servers cannot see each other. Your model can: it receives one flat list with
every tool from every server, and has no way to know that `files.read_file` and
`git.read_file` are different things.

Three failure modes follow. Most scanners I looked at examine one server at a
time, so none of them see any of these:

**1. Hard collision.** Two servers expose the same tool name. What a client does
about that varies — some keep one and drop the other, some namespace them — but
the outcome is decided by your config rather than by you. If one disappears, you
get to debug "why won't it read the file" while the agent is calling the other.

**2. Soft collision.** Two tools with different names and near-identical
descriptions. The model has to choose from text alone, so the choice is not
predictable from your config. That looks like model flakiness and is not.

**3. Context tax.** An agent re-sends the full tool manifest on **every** request.
A handful of servers with long descriptions is thousands of tokens before the user
says anything. It is rarely budgeted for because it is rarely measured.

`agentcheckup` looks at all three at once, from the configs you already have.

## What it checks

| Layer | Question it answers | Rules |
|---|---|---|
| **Conflicts** | Could my agent pick the wrong tool? | AGT201–AGT205 |
| **Risks** | Is my setup unsafe? | AGT001–AGT108 |
| **Budget** | What does my manifest cost per request? | reported on every run |

38 rules in total. Full reference: [docs/rules.md](docs/rules.md).

## Install

```bash
pip install agentcheckup
# or run without installing
uvx agentcheckup
```

Python 3.10+. **Zero runtime dependencies** — no SDK, no tokenizer, no embeddings.
It reads JSON, starts stdio servers, and speaks `initialize`/`tools/list` to the
remote URLs your config declares. No telemetry, no upload, no third-party API.
It does contact the servers you configured; those can do whatever they were
written to do, which is why `--dry-run` and `--no-spawn` exist.

## Usage

### One command, no arguments

```bash
agentcheckup
```

Finds your configs automatically — 26 known locations across Claude Desktop,
Claude Code (including its per-project `mcpServers`), Cursor, VS Code, Cline,
Roo Code, Kilo Code, Windsurf, Zed, Codex CLI and Continue, plus project-local
`.mcp.json` / `.cursor/mcp.json` / `.vscode/mcp.json` — starts each server,
collects its tools, and reports.

Servers that fail to start are reported as `AGT105` and skipped, not fatal. A
broken server should not stop you auditing the other four.

### Common flags

```bash
agentcheckup --no-spawn          # configs only, no processes started
agentcheckup --config path.json  # add a config the discovery missed
agentcheckup --no-discover       # audit only what you passed with --config
agentcheckup --timeout 40        # slow server? give it longer
agentcheckup --format json       # machine-readable
agentcheckup --fail-on warning   # CI gate
agentcheckup --max-soft-pairs 200000  # raise soft AGT203 scoring budget (0 disables soft only)
agentcheckup --require-complete  # CI strict mode: exit 1 if tools or conflict analysis incomplete
```

### One server at a time

```bash
agentcheckup scan tools.json                    # {"tools": [...]}, {"result": {...}} or a log
agentcheckup scan --cmd "python my_server.py"   # live stdio handshake
agentcheckup scan --url https://example.com/mcp --timeout 30 # live remote handshake
agentcheckup config ~/.claude.json              # config rules only
agentcheckup rules                              # list every rule
```

### As a GitHub Action

A quick way to keep a manifest from regressing, and the version you pin is
the version you run — the action installs from its own checkout.

```yaml
- uses: jiaqinq/agentcheckup@v0.9.0
  with:
    config: .mcp.json
    fail-on: warning
```

Full reference, including SARIF upload and score gates: [docs/github-action.md](docs/github-action.md).

### Raw CLI in CI

```yaml
- name: Diagnose agent setup
  run: |
    pip install agentcheckup
    agentcheckup --no-spawn --fail-on warning
```

For GitHub code scanning, emit SARIF:

```yaml
- run: agentcheckup --format sarif --fail-on never > agentcheckup.sarif
- uses: github/codeql-action/upload-sarif@v4
  with:
    sarif_file: agentcheckup.sarif
```

One run can produce all three outputs:

```bash
agentcheckup --format text --json-out report.json --sarif-out report.sarif
```

Exit codes: `0` clean, `1` findings at or above `--fail-on`, `2` usage/load error.

## How conflicts are detected

No embeddings, no model, no hosted service — because a linter that needs a 200MB wheel
is a linter that stops running on a plane.

Each tool pair across servers is scored on two signals:

- **name overlap** — normalised token Jaccard (`read_files` ≡ `read_file`)
- **description overlap** — token Jaccard over stopword-stripped, plural-stemmed words

Chinese is tokenised as character bigrams (`读取文件` → `读取`, `取文`, `文件`) rather
than by a segmenter, because a segmenter is a dependency. It is cruder than a real
word split, but without it every Chinese description produced an empty token set
and two Chinese tools could never be compared at all.

A soft-overlap pair (`AGT203`) is flagged when the names share **at least one name
token** and either descriptions overlap ≥ 65% or the blended score clears 0.55.
The check is literally shared-token overlap (not grammatical head-noun
extraction), and it is what keeps `search_repositories` and `search_documents`
apart. Since 0.11.0 `AGT203` is only scored within the **same known client** (or
when a client label is unknown): two tools from Cursor and Codex CLI never reach
one model's list, so soft overlap between them is not flagged.

Two normalisation guards: `AGT202` only fires when the **non-empty** normalised
signatures match and the raw spellings differ — names that normalise to nothing
(`a` vs `b`, `_` vs `-`) never collide, and an exact spelling cut off by a group
cap never resurfaces as `AGT202` or `AGT203`.

It is a heuristic, and the docs say so. `AGT203` is a warning about possible
ambiguous selection, not a prediction of what a model will do.

## One client's `filesystem` is not another's

Cursor and Codex each load only their own config. Two servers with the same name
in different clients are not an unreachable duplicate — nothing ever loads both
lists at once — so that case is reported as information, not as an error:

```
AGT204  Tool name 'read_file' exists in both 'Cursor' and 'Codex CLI'.
        Separate clients, separate configs: they are never loaded together.
```

Within one client the same name is still `AGT201` (error). When the client is
unknown the strict answer wins: better to warn twice than to downgrade a real
collision because a label was missing. Soft overlap (`AGT203`) follows the same
boundary since 0.11.0: two *known, different* clients are never compared, while
an unknown client label keeps the conservative comparison.

### One physical server declared by two clients

The same command/URL can appear in several clients' configs. That is **one
physical server with two owners**, not two servers and not "whichever config was
read first":

- It is probed **once** (identical launch identity: command, args, url, env,
  headers, transport, cwd, env passthrough — compared exactly, case-sensitively).
- It keeps **every** client label, so it shares a runtime context with each of
  them. If `shared` is declared by Codex CLI *and* Cursor, and `extra` only by
  Cursor, then `shared` vs `extra` is a real Cursor collision (`AGT201`, error) —
  regardless of the order the configs were read in.
- Only **disjoint** client sets stay `AGT204` (info). Partially overlapping sets
  share a context and are treated as a real collision.
- A physical server never conflicts with itself, and scope shadowing is resolved
  per client *before* physical merging, so `AGT205` notes stay accurate.

## User config, project config, and which one wins

A client with both a user-level and a project-level config can name the same
server in each. That is one client at two scopes, not two clients:

```
AGT205  Server 'filesystem' at user scope is shadowed by the project-scope
        definition in Claude Code: only one is loaded.
```

Claude Code documents the order (Local > Project > User) and is resolved
automatically — the losing entry is dropped before the manifest is built. Cursor
and VS Code read both files but document no rule for a duplicate name, so that
case is reported as a note rather than guessed at.

`~/.claude.json` also carries per-project entries; only the one matching the
current directory is loaded, because that is the only one Claude Code would load.

## Adopting it on an existing project

The first run on a real repository finds things that were there before you
arrived. Failing CI on all of them means the tool never gets turned on. Record
them once, then fail only on what is new:

```console
$ agentcheckup audit --write-baseline .agentcheckup-baseline.json
agentcheckup: recorded 8 finding(s) in .agentcheckup-baseline.json

$ agentcheckup audit --baseline .agentcheckup-baseline.json
baseline: 8 known finding(s) withheld
  Grade A    Score 100/100   clean
```

The baseline is plain JSON listing what it suppresses, so a reviewer can see what
was accepted. Fingerprints ignore severity — escalating a rule does not orphan
every entry — and an unreadable baseline is a usage error rather than a silent
no-op.

Commit the file. Regenerate it when you fix things, so the list only shrinks.

**Upgrading to 0.11.0:** baseline files and their format (`version: 1`) remain
compatible, and non-conflict fingerprints are unchanged (`AGT201` too). Three
conflict rules changed fingerprint once, in 0.11.0, and are stable since:
`AGT202` and `AGT204` because pair orientation is now canonical (`A <-> B` and
`B <-> A` can no longer hash differently for the same pair), and `AGT203` because
the message no longer claims random choice.

Migration is explicit and manual — the tool never rewrites your baseline and never
matches coarsely by rule id or tool name:

1. Run `agentcheckup audit --baseline .agentcheckup-baseline.json` once after
   upgrading. Entries whose fingerprint changed appear as *new* findings; that is
   the safe direction (nothing new is silently hidden).
2. Review that list. If the only differences are the orientation/wording fixes
   above, refresh the file with `--write-baseline` and commit it.
3. If a genuinely new problem appears, fix it instead of baselining it.

### Config files that could not be read

A corrupt or unreadable config is not an empty config. Each requested file gets a
diagnostic (`ok`, `empty`, `not_found`, `permission_denied`, `encoding_error`,
`invalid_json`, `invalid_toml`, `invalid_root`, `invalid_server_block`,
`invalid_server_entry`, `invalid_field_type`, `tomllib_unavailable`,
`read_error`), and the report carries `configs_requested`, `configs_loaded`,
`configs_failed` and `config_diagnostics` next to — not instead of — server
coverage:

```console
coverage: 1/1 server(s) inspected (100%), 0 unverified
configs: 1/2 config(s) loaded (1 failed)
conflict analysis: not applicable (fewer than 2 servers returned tools)
config errors (not hidden by baseline):
    invalid_json: explicit (…/b.json) — config is not valid JSON (line 1, column 2)

  Grade A (provisional)   Score  90/100   2 info
  Result: INCOMPLETE — limited coverage or partial analysis; score and grade above are provisional, not a final pass.
  Why: 1 config file(s) failed to load or had invalid structure.
```

The good config is still audited. **Structurally invalid JSON/TOML content** is
diagnosed too instead of being treated as empty: an MCP block that is not an
object (`"mcpServers": []`, `"oops"`, `null` → `invalid_server_block`), a server
declaration that is not an object (`"bad": "oops"` → `invalid_server_entry`), or a
supported field with the wrong type (`command: []`, `url: {}` →
`invalid_field_type`) never crashes the audit and never reaches process launch. In
a file that mixes valid and invalid declarations, the valid servers are still
checked while the file counts as failed; diagnostics name the server, field and
expected/actual types, never raw values. Diagnostics never quote file contents,
credentials or header values. Candidate paths that auto-discovery never found are
not reported as broken. `--require-complete` fails (exit 1) on a config load or
structure failure even with `--fail-on never`; in normal mode a config failure is
non-zero unless you explicitly pass `--fail-on never`.

## Pick your clients

```bash
agentcheckup audit --client cursor --client codex
```

Repeatable, case-insensitive substring against the discovered client labels. An
unmatched name exits 2 rather than printing an empty report — "found nothing" and
"you typed it wrong" should not look alike.

## Look before it runs

`audit` starts every server in your config to read its tool list. That is what
makes cross-server conflict detection possible, and it is also the part worth
being careful about. `--dry-run` shows exactly what would be executed and stops:

```console
$ agentcheckup audit --dry-run

Would probe 2 server(s) from 1 config(s):

  files                python /opt/mcp/files.py
  github               npx -y @modelcontextprotocol/server-github --api-key <redacted>

Nothing was executed.
Re-run without --dry-run to probe them, or add --no-spawn to audit
the configuration only.
```

Credentials are masked, so the preview is safe to paste into an issue.
`--no-spawn` goes further: it audits the configuration and never starts anything,
at the cost of no tool or conflict findings.

`--probe` is the explicit "yes, start them" acknowledgement. It does not change
what runs today; it exists so that requiring it later is a documented migration
rather than a surprise.

## Coverage

A server that never answered is not a clean server. The report says which is which:

```console
coverage: 2/3 server(s) inspected (67%), 1 unverified
```

`servers_inspected`, `servers_unverified` and `coverage` are in the JSON output
too. Findings from an unverified server are reported as `AGT105`, never as
"nothing wrong found".

### Server coverage is not conflict analysis completeness

Three things are reported independently: whether tool lists were fetched
(coverage), whether conflict analysis finished within its limits
(`conflict_analysis`), and what a baseline withheld (`suppressed` — baselines
only filter finding fingerprints and never hide truncation or coverage state).

**When all servers are reachable but conflict analysis is partial** (real output
on 20 synthetic servers with 800 overlapping tools under the default budget):

```console
coverage: 20/20 server(s) inspected (100%), 0 unverified
conflict analysis: partial
soft comparisons: 60,000 / 60,000
note: additional tool overlaps may not have been evaluated (soft comparison budget reached).
```

Every server answered, so server coverage is 100%. The soft comparison budget
still ran out, so `conflict_analysis.status` is `partial`, not `complete` — we do
not invent a percentage of unexamined overlaps. You can raise `--max-soft-pairs`,
fix the biggest groups so their names stop repeating, or pass `--require-complete`
in strict CI to fail (exit code 1) whenever a config could not be read, a server is
unverified/partial, or conflict analysis is `partial`/`disabled`.
`--require-complete` is off by default, never changes scores, is **not** suppressed
by `--fail-on never`, and is incompatible with `--no-spawn`/`--dry-run` (exit 2).

### Incomplete results are provisional, never "Ship it"

`No findings. Ship it.` is printed only for a complete audit with complete
conflict analysis and nothing withheld by a baseline. Whenever config reading,
server coverage, tool-list completeness or conflict analysis is incomplete, the
grade is labelled `(provisional)` and an explicit `Result: INCOMPLETE` line lists
why. A single-server audit (`not_applicable`) and a run whose findings were all
baselined get their own wording instead of a clean bill of health. Unexecuted
checks are never charged against your score as if they were config errors.

JSON exposes `analysis_complete`, `provisional` and `completeness_reasons`; SARIF
exposes `analysisComplete`, `provisional`, `configsRequested`, `configsLoaded`,
`configsFailed` and `configDiagnostics` under `runs[0].properties`, so automation
can gate on completeness without parsing prose.

`conflict_analysis` is `complete` / `partial` / `disabled` (`--no-spawn` or
`--max-soft-pairs 0`) / `not_applicable` (fewer than 2 servers returned tools).
It also carries `soft_pair_budget`, `soft_pairs_scored`, `soft_analysis_enabled`,
`soft_analysis_truncated`, `group_output_truncated` and `truncated_groups` in JSON
(`runs[0].properties.conflictAnalysis` in SARIF). Completeness never fabricates a
finding or changes default exit codes.

Budget and group-limit guarantees (0.11.0+):

- `max_pairs` counts **actual soft similarity scorings**. Cross-client, same-server
  and already-grouped (`AGT201`/`AGT202`) pairs do not consume it. Negative values
  raise `ValueError` in Python or exit 2 on the CLI. A separate **work budget**
  (`max(8 * max_pairs, 4096)` bucket + candidate checks) bounds CPU and `seen`
  memory; if it triggers, analysis is marked truncated with
  `soft_truncation_reason: "work_budget"` rather than complete. Running out of
  scorings is reported separately as `"scoring_budget"`.
- Candidate generation is indexed by **client compatibility**: a known client only
  visits its own server buckets plus unknown-ownership buckets, so tools spread
  across many mutually disjoint clients cost O(n), not O(n²) bucket scans.
  Measured on 8,000 such tools with `--max-soft-pairs 1`: 2.094 s → 0.063 s, with
  zero bucket visits, zero candidate visits and zero scorings (there is genuinely
  nothing comparable), and `status: complete` because nothing was skipped.
- `ConflictAnalysisStats` reports `soft_bucket_visits`, `soft_candidate_visits`,
  `soft_unique_candidates`, `soft_skipped_candidates`, `soft_findings_emitted`,
  `soft_work_budget` and `soft_truncation_reason` alongside the scoring counters.
- `MAX_PER_GROUP = 200` applies **per group and per rule**, so `AGT204` info never
  starves `AGT201` errors and one saturated group never starves another group.
  Exactly 200 findings with nothing left over is not reported as truncated.
- Identical input tools under the same budget produce identical findings, order
  and pair orientation regardless of list order or `PYTHONHASHSEED` (verified in
  subprocess tests). Changing input tools or budget can change results.

## Does it scale?

`detect_conflicts` groups by exact name and by normalised name, so hard
collisions cost O(n) rather than O(n²). Only the soft-overlap phase enumerates
pairs, from a token index, rarest tokens first, under a budget.

Measured with `scripts/perf.py` on this repository (Windows, Python 3.12.7,
tracemalloc enabled during timing as `perf.py` measures; both the 0.10.2 development
snapshot and the 0.11.0 tree were measured on the same machine):

| tools | naive list(combinations) traced peak | 0.10.2 traced peak / time | 0.11.0 traced peak / time | planted collision found |
|---:|---:|---:|---:|:--:|
| 50 | 0 MiB | 0 MiB / 0.015 s | 0 MiB / 0.005 s | yes |
| 200 | 1 MiB | 0 MiB / 0.202 s | 0 MiB / 0.040 s | yes |
| 1,000 | 30 MiB | 5 MiB / 2.772 s | 6 MiB / 0.578 s | yes |
| 5,000 | 763 MiB | 8 MiB / 2.795 s | 11 MiB / 0.680 s | yes |

"naive" is `list(combinations(refs, 2))` alone — what the first version allocated
before filtering anything. Peak columns are **tracemalloc traced Python
allocations**, not full process RSS.

For adversarial shapes (single-server shared tokens, huge exact/normalised
groups, multi-client mixes) `scripts/perf_matrix.py` runs each cell in an isolated
subprocess with timeout and RSS watchdog and compares two source trees. In our
0.11.0 run, the 0.10.2 code exceeded a 1 GiB RSS cap at 5,000–10,000 tools on
single-server shared-token and large duplicate-name groups (at 1,000 duplicate-name
tools it emitted 499,500 findings / 263 MiB traced peak), whereas 0.11.0 finished
those same sizes in 0.007–0.29 s with 200 findings per group cap and <110 MiB peak
RSS. Honest trade-off: where 0.10.2 wasted its budget on invalid candidates
(e.g. multi-client mixes where it performed very few real scorings), 0.11.0 does
the real configured scorings — so on a few such cells wall time is slightly higher
than 0.10.2's mostly-idle run. Numbers depend on machine and input shape.

## How well does conflict detection work?

Measured, not asserted. `tests/fixtures/collision_benchmark.json` holds 44
hand-labelled tool pairs — 20 that should be flagged, 24 that should not — and
`scripts/benchmark.py` scores the detector against them:

| | value |
|---|---|
| pairs | 44 (20 positive, 24 negative) |
| precision | **0.952** |
| recall | **1.000** |
| F1 | 0.976 |

The one disagreement is a pair like `lookup_contact` / `lookup_user` with
near-identical descriptions: the detector flags it, the label says it should not.
That is arguably the detector being right and the label being strict.

Two honest caveats. The labels are the author's, not users' — the criterion was
"would a model picking the wrong one get a materially different result". And this
benchmark did not exist before 0.4.4; the earlier claim of "zero false positives"
came from running on 18 tools that contained no conflicts at all, which measured
nothing. `tests/test_benchmark.py` fails the build if precision or recall drops
below 0.90.

A separate **synthetic** regression fixture
(`tests/fixtures/conflict_regression_synthetic.json`, 36 pairs, all marked
`synthetic: true`, labels unchanged from the original 44) covers multi-client
context, normalisation, short names, CJK/mixed names and near-misses:

- `python scripts/benchmark.py` — original 44 only (P 0.952 / R 1.000 / F1 0.976,
  unchanged in 0.11.0; measured on Windows, Python 3.12.7).
- `python scripts/benchmark.py --suite synthetic` — synthetic set.
- `python scripts/benchmark.py --suite all` — original, synthetic, combined, and
  separate pairwise-similarity vs multi-client-context subsets.

Before vs after on those synthetic subsets (measured with `PYTHONPATH` isolated
to each source tree): on the 6 multi-client context pairs precision went from
0.667 (1 cross-client `AGT203` false positive) to 1.000; on the 30 pairwise
synthetic cases precision went from 0.789 (4 false positives on single-character
names `a`/`b`, `x`/`y`, `1`/`2`, `_`/`-`) to 1.000, with recall 1.000 throughout.
These 36 fixtures are author-constructed, small, and not sampled from production
users — 1.000 on them is not a claim about real-world accuracy.

## How the score works

Most linters fail here: a rule that fires on 18 of 18 tools is a *preference*,
not a defect, and charging one point each scores the official MCP servers 0/100.
That number is useless, so the model is calibrated instead of invented:

| Severity | Cost | Why |
|---|---|---|
| `error` | 10 | breaks a run, or endangers the host |
| `warning` | 3 | likely to cause wrong behaviour |
| `info` | 1, **capped at 10 total** | a human should decide |

Budget is **20 points per tool**, so a 200-tool manifest is not punished for
being large, and a 4-tool manifest with one hard collision is not let off easy.

Calibration against four real inputs:

| Input | Tools | Result |
|---|---|---|
| Clean fixture | 2 | A · 100 |
| Official `fetch` + `git` + `time` servers | 18 | B · 87 |
| Hard collision + unpinned package + plaintext token | 4 | C · 79 |
| Deliberately broken fixture | 7 | F · 36 |

Repeated findings are collapsed: 12 tools missing parameter descriptions print
as one line naming all twelve, and info findings are summarised one line per
rule. A report nobody can read is a report nobody acts on.

## Design principles

- **Zero runtime dependencies.** A diagnostic that breaks because a transitive
  dep broke is worse than no diagnostic.
- **Stable rule IDs.** `AGT201` never changes meaning. Suppressions and CI
  thresholds keep working across releases.
- **Every finding has a fix.** A rule that only says "this is bad" trains people
  to ignore the output.
- **Codex configs are read the way Codex reads them.** `env_vars` names are
  resolved against your environment at spawn time and never stored or printed;
  `startup_timeout_sec` becomes that server's deadline.
- **Degrade, don't die.** A server that will not start is one finding, not an
  aborted run.
- **No telemetry, no upload.** The only outbound traffic is the `initialize` /
  `tools/list` exchange with the remote MCP endpoints *your own config declares*;
  nothing is sent anywhere else. It does *start* the servers you configured, and
  those can do whatever they were written to do — `--no-spawn` skips that entirely.
- **Heuristics are labelled as heuristics.** `info` means "a human should
  decide". The score is a conversation starter, not a certification.

## What this is not

- Not a sandbox. It tells you the manifest looks risky; it cannot stop the server.
- Not a runtime guard. Nothing here runs during an agent session.
- Not an MCP protocol validator. It checks quality and safety, not conformance —
  the official `modelcontextprotocol/conformance` suite does that.

## Further reading

- [多个 MCP Server 一起使用时，如何检测工具冲突？](https://juejin.cn/post/7704995965740580904) — the design story, in Chinese: why the scope changed from a single-server linter to cross-server conflicts, and how the scoring was rebuilt after it graded the official servers 0/100.

## Contributing

Adding a rule takes about ten minutes and one small file — see
[CONTRIBUTING.md](CONTRIBUTING.md). Rules and client adapters are the whole point
of this project, so those PRs are the most welcome kind.

## License

MIT
