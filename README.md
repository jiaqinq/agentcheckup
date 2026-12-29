# agentcheckup

**MCP tool conflict detector and config auditor for AI agents.** Check for
name collisions, overlapping descriptions, risky settings and tool-manifest
token overhead across the MCP servers your clients use.

[简体中文](README.zh-CN.md)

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
agentcheckup audit --dry-run
```

Review the commands and remote URLs in the preview. Running `agentcheckup`
without flags starts configured stdio servers and contacts remote endpoints.
Use `agentcheckup --no-spawn` to check settings without probing servers.

The [sample config](tests/fixtures/ci_config.json) declares two mock servers.
From the repository root, `agentcheckup audit --no-discover --config tests/fixtures/ci_config.json`
runs just those fixtures. Both offer `read_file`, so this example exits 1.
Here is an excerpt from the report.

```console
  Grade B    Score  88/100   1 error

  CONFLICTS (1)
    AGT201  Tool name 'read_file' is exposed by both 'files' and 'git'.  [files/read_file <-> git/read_file]
```

## What it does

| | |
|---|---|
| **Cross-server conflicts** | Exact tool names (`AGT201`), normalised names (`AGT202`) and possible ambiguity from similar names and descriptions (`AGT203`). Informational findings cover matching names across disjoint clients (`AGT204`) and repeated server names across scopes of a client (`AGT205`). |
| **MCP config risks** | Unpinned `npx`/`uvx` packages, plaintext credentials, filesystem servers rooted at a volume root, shell wrapping, permission-bypass flags, prompt injection hidden in tool descriptions. |
| **Tool-manifest overhead** | Estimated tokens for the combined tool definitions the audit collected. Actual usage depends on which tools the client sends and the model's tokenizer. |
| **Remote servers** | `url` servers are introspected over Streamable HTTP (JSON or SSE), not skipped, so their tools take part in conflict detection. See [remote MCP servers](docs/remote-mcp-servers.md). |
| **Bounded conflict analysis** | Soft scoring is capped by `--max-soft-pairs` (default 60,000 real scorings, not candidate tuples) and candidate generation by a separate work budget; each conflict group has its own per-rule 200-finding cap; cross-client soft overlap is not flagged; `conflict_analysis.status` reports `complete` / `partial` / `disabled` / `not_applicable` separately from server coverage, with explicit truncation reasons. |
| **CI integration** | `--format sarif`, `--fail-on`, `--min-score`, `--baseline`, `--require-complete`, and a GitHub Action. |

38 rules, zero runtime dependencies, Python 3.10+.

## Who it is for

People running **more than one MCP server** in Claude Desktop, Claude Code, Cursor,
Codex CLI, VS Code, Windsurf, Zed, Continue, Cline, Roo Code or Kilo Code — and who
have hit a moment where the agent called the wrong tool and nothing in the logs
explained why.

With a single server, you can still check its settings, inspect its tool schemas
and estimate manifest size. Cross-server comparisons need tools from at least
two servers.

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
| [Detecting MCP tool name conflicts](docs/mcp-tool-conflict-detection.md) | Conflict types and normalisation rules |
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

`--dry-run` previews commands and endpoints without probing any servers.
`--no-spawn` checks the configuration, including scope overlaps (`AGT205`).
Tool checks and cross-server tool comparisons need the manifests returned by
`tools/list`.

## Why cross-server

When a client combines tools from several servers, each manifest may look
reasonable on its own. Three issues are easier to spot in the combined list.

**1. Name collisions.** Two servers can both offer `read_file`. A client might
prefix the names or keep just one definition. Check how your client resolves
the name before renaming tools.

**2. Soft overlap.** Tools with similar names and descriptions may be hard to
distinguish. `AGT203` suggests where to clarify when each tool should be used.

**3. Context cost.** Long descriptions and parameter schemas add up when a
client sends a full manifest. The estimate covers the combined list, which may
span several clients. Any one request can include a different subset.

## What it checks

| Layer | Question it answers | Rules |
|---|---|---|
| **Conflicts** | Which names, descriptions or scopes overlap? | AGT201–AGT205 |
| **Tool and config checks** | Which schemas, descriptions or settings need review? | AGT001–AGT044, AGT101–AGT108 |
| **Budget** | How many tokens might the collected manifest occupy? | Estimated for tool manifests |

See the [rule reference](docs/rules.md) for all 38 rules.

## Install

```bash
pip install agentcheckup
# or run without installing
uvx agentcheckup
```

Python 3.10+. **Zero runtime dependencies.** For Codex TOML configs, use
Python 3.11+ so the standard library includes `tomllib`. Python 3.10 reports
`tomllib_unavailable` for those files. JSON configs work on both.

## Usage

### One command, no arguments

```bash
agentcheckup
```

The default `audit` command checks 26 candidate locations across Claude Desktop,
Claude Code (including per-project `mcpServers`), Cursor, VS Code, VSCodium, Cline,
Roo Code, Kilo Code, Windsurf, Zed, Codex CLI and Continue, including
`.mcp.json`, `.cursor/mcp.json` and `.vscode/mcp.json` in the current directory.
It resolves scopes and deduplicates launch configurations before starting stdio
processes and querying remote Streamable HTTP endpoints for their tools.

A failed or partial tool listing produces `AGT105`. The audit continues with
the available tools and marks the result provisional.

### Common flags

```bash
agentcheckup --no-spawn          # configs only, no processes started
agentcheckup --config path.json  # add a config the discovery missed
agentcheckup --no-discover --config path.json  # audit only this config
agentcheckup --timeout 40        # slow server? give it longer
agentcheckup --format json       # machine-readable
agentcheckup --fail-on warning   # CI gate
agentcheckup --max-soft-pairs 200000  # raise soft AGT203 scoring budget (0 disables soft only)
agentcheckup --require-complete  # fail for incomplete configs, tool lists or analysis
```

### Which server contributes the most tokens? (0.12.0)

From the repository root with this checkout installed in an isolated environment,
run the two bundled mock servers without reading any client configuration.

```bash
agentcheckup audit --no-discover --config tests/fixtures/ci_config.json --token-breakdown --max-manifest-tokens 450 --fail-on never
```

The combined list is about 442 tokens. The two lists are estimated separately
at 228 and 215 tokens. Independent rounding and JSON delimiters can affect the
sum. The budget uses the combined list. Clients may send only a subset.

`--token-breakdown` ranks the first ten servers in text output. Use `--verbose`
for all rows. JSON and SARIF include all rows. No additional probes are made.
`--max-manifest-tokens N` exits 1 if the combined estimate exceeds N or any
configuration or tool list was incomplete, even with `--fail-on never`. That
flag silences the mock collision for this example. See the
[budget and output reference](docs/mcp-tool-manifest-token-cost.md).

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
- uses: jiaqinq/agentcheckup@v0.12.0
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
    agentcheckup --no-discover --config .mcp.json --no-spawn --fail-on warning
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

Exit code `0` means the configured checks passed. A report can still contain
warnings or be incomplete. Code `1` means a severity threshold (default
`error`), score gate, manifest budget or completeness check failed. An audit also fails on
configuration errors unless `--fail-on never` applies. Code `2` covers usage
and input errors, such as a missing scan file.

## How conflicts are detected

The comparison runs locally. Exact and normalised names are grouped first.
For the remaining soft-overlap candidates, two signals contribute to the score.

- **name overlap** — normalised token Jaccard (`read_files` ≡ `read_file`)
- **description overlap** — token Jaccard over stopword-stripped, plural-stemmed words

Chinese is tokenised as character bigrams (`读取文件` → `读取`, `取文`, `文件`) rather
than by a segmenter, because a segmenter is a dependency. It is cruder than a real
word split, but without it every Chinese description produced an empty token set
and two Chinese tools could never be compared at all.

For `AGT203`, the two names must share **at least one normalised token**.
The default thresholds are a description overlap of at least 65% or a blended
score of at least 0.55 (`0.45 × name + 0.55 × description`, rounded to three
decimals). For example, `read_file` and `write_file` both contain `file`, so
the description matters. Disjoint known client sets skip this check. Unknown
client ownership keeps the comparison enabled.

Two normalisation guards: `AGT202` only fires when the **non-empty** normalised
signatures match and the raw spellings differ — names that normalise to nothing
(`a` vs `b`, `_` vs `-`) never collide, and an exact spelling cut off by a group
cap never resurfaces as `AGT202` or `AGT203`.

It is a heuristic, and the docs say so. `AGT203` is a warning about possible
ambiguous selection, not a prediction of what a model will do.

## Which clients can see both tools?

A matching tool name on two servers owned by disjoint sets of clients produces
an informational `AGT204`. For example, Cursor and Codex CLI can each have a
`read_file` tool in independent configurations.

If two different servers in the same client expose the same tool name, the
audit reports `AGT201` (error). It uses the same conservative rule when client
ownership is unknown.

### One physical server declared by two clients

If several clients declare a server with an identical launch configuration,
the audit combines those declarations while preserving each client label.

- It is probed **once** (identical launch identity: command, args, url, env,
  headers, transport, cwd, env passthrough — compared exactly, case-sensitively).
- It keeps **every** client label, so it shares a runtime context with each of
  them. If `shared` is declared by Codex CLI *and* Cursor, and `extra` only by
  Cursor, a tool name exposed by both servers in Cursor triggers `AGT201`
  regardless of the order the configs were read in.
- Matching tool names with **disjoint** known client sets produce `AGT204`
  (info). A shared client brings both tools into the same context.
- A physical server never conflicts with itself, and scope shadowing is resolved
  per client *before* physical merging, so `AGT205` notes stay accurate.

## User config, project config, and which one wins

A client can define a server name at both user and project scope. The
audit reports `AGT205` and, for Claude Code, applies the order Local >
Project > User before fetching tools. Only the `~/.claude.json` per-project
entry matching the current directory participates. For clients without a
precedence rule in AgentCheckup, the audit flags the overlap and leaves
the choice to the client.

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

`--client` matches discovered config labels by case-insensitive substring.
Repeated options select the union of matches. With no matches and no explicit
`--config`, the command exits 2.

## Look before it runs

Before running an audit, preview the selected commands and remote URLs
with `--dry-run`.

```console
$ agentcheckup audit --dry-run

Would probe 2 server(s) from 1 config(s):

  files                python /opt/mcp/files.py
  github               npx -y @modelcontextprotocol/server-github --api-key <redacted>

Nothing was executed.
Re-run without --dry-run to probe them, or add --no-spawn to audit
the configuration only.
```

The preview masks recognised credentials. Check the remaining arguments,
paths and hostnames before sharing it. `--no-spawn` checks the configuration
without starting processes or contacting remote endpoints.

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

The audit reports config loading, server coverage, conflict analysis and
baseline suppression separately. A baseline filters matching findings only.
It cannot hide an unreadable config, a partial tool list or truncated analysis.

An excerpt from a synthetic audit with 20 servers and 800 overlapping tools
illustrates the difference.

```console
coverage: 20/20 server(s) inspected (100%), 0 unverified
conflict analysis: partial
soft comparisons: 60,000 / 60,000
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

For `audit`, `No findings. Ship it.` requires a complete audit with complete
conflict analysis, no findings and nothing withheld by a baseline. Whenever config reading,
server coverage, tool-list completeness or conflict analysis is incomplete, the
grade is labelled `(provisional)` and an explicit `Result: INCOMPLETE` line lists
why. A single-server audit (`not_applicable`) and a run whose findings were all
baselined get their own wording. Completeness itself has no score penalty.
Individual findings, including `AGT105`, still count toward the score.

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

`detect_conflicts` groups tools by exact and normalised name and checks
pairs within matching groups. Soft overlap uses an index of name tokens and
visits rarer tokens first, subject to the scoring and work budgets.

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

The author labelled 44 tool pairs in
[the regression fixture](tests/fixtures/collision_benchmark.json). Running
`python scripts/benchmark.py` on 0.11.0 gave the following results.

| | value |
|---|---|
| pairs | 44 (20 positive, 24 negative) |
| precision | **0.952** |
| recall | **1.000** |
| F1 | 0.976 |

The one false positive was `n17`. The descriptions of `lookup_contact` and
`lookup_user` share almost all their words, but the tools query different
objects. The labels reflect the author's judgement. `tests/test_benchmark.py`
fails the build if precision or recall drops below 0.90.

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

The score uses the findings left after baseline filtering. Each `error`
costs 10 penalty points, each `warning` costs 3, and each `info` costs 1
with a combined cap of 10 for all info findings.

```text
penalty = 10 × errors + 3 × warnings + min(infos, 10)
budget  = 20 × max(count, 1)
score   = round(100 × max(0, 1 − penalty / budget))
```

For `audit` and `scan`, `count` is the number of collected tools. For
`config` it is the number of servers. An audit with `--no-spawn` collects no
tools, so its budget is 20. In the example above, one error across four tools
costs 10 out of 80 points. The score rounds to 88 (grade B), and the error
still fails the default severity gate.

Text reports group repeated risks and summarise info findings by rule.
Use `--format json` for individual findings. Check `analysis_complete`
alongside the score to distinguish provisional results.

## Design principles

- **Zero runtime dependencies.** A diagnostic that breaks because a transitive
  dep broke is worse than no diagnostic.
- **Stable rule IDs.** A rule keeps its meaning across releases. Review the
  migration notes for changes to individual finding fingerprints.
- **Every finding has a fix.** A rule that only says "this is bad" trains people
  to ignore the output.
- **Codex configs are read the way Codex reads them.** `env_vars` names are
  resolved against your environment at spawn time and never stored or printed;
  `startup_timeout_sec` becomes that server's deadline.
- **Degrade, don't die.** A server that will not start is one finding, not an
  aborted run.
- **No telemetry.** A live audit contacts the configured MCP endpoints and
  starts local servers, which may make their own network requests. `scan --url`
  contacts the specified endpoint. Use `audit --no-spawn` for offline config checks.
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
