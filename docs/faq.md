# FAQ

## What is agentcheckup?

An open-source Python CLI and GitHub Action that audits MCP (Model Context
Protocol) configurations for AI agents. It does three things:

1. **Cross-server tool conflict detection** — the same tool name exposed by two
   servers, or two tools whose descriptions overlap enough that a model cannot
   reliably tell them apart.
2. **Configuration risk auditing** — unpinned packages, plaintext credentials,
   filesystem servers rooted at a volume root, prompt injection hidden in
   descriptions, and similar.
3. **Tool-manifest token estimation** — a rough figure for what your agent re-sends
   on every request.

Zero runtime dependencies. Python 3.10+.

## Is this the same as the `agentcheckup` npm package?

No. They are different projects by different authors:

| | this project | the npm one |
|---|---|---|
| Install | `pip install agentcheckup` | `npx agentcheckup` |
| Language | Python 3.10+ | Node.js 22.12+ |
| Job | Cross-server tool conflicts, config risk, manifest cost | What each coding agent loads from a repository |
| Source | [jiaqinq/agentcheckup](https://github.com/jiaqinq/agentcheckup) | a different repository |

The npm package was published first; the name was not available there. If a search
result sent you to the wrong one, that is why.


## Who is it for?

People running more than one MCP server in Claude Desktop, Claude Code, Cursor,
Codex CLI, VS Code, Windsurf, Zed, Continue, Cline, Roo Code or Kilo Code — and
who have hit a moment where the agent called the wrong tool and nothing in the logs
explained why.

If you run one server, there is nothing here for you: a single server cannot
collide with itself.

## Is it an MCP server linter?

Partly. It lints the *tool definitions* a server publishes — names, descriptions,
schemas, annotations — with 24 rules, plus 7 suite-level rules that only make sense
across several servers, and 7 on the configuration itself. 38 in total.

It does not lint server source code, and it does not check the protocol handshake
against the specification. For protocol conformance, the official conformance suite
is the right tool.

## How does conflict detection work?

Token-set Jaccard similarity. No embeddings, no model, no network.

```
name_sim = J(name_tokens(a), name_tokens(b))
desc_sim = J(tokens(a.description), tokens(b.description))
blended  = 0.45 * name_sim + 0.55 * desc_sim
```

Names are split on camelCase, PascalCase, separators and plural stems, so
`readFiles`, `read_files` and `Read-Files` all reduce to `{read, file}`. Chinese
names become character bigrams.

Full detail: [detecting MCP tool name conflicts](mcp-tool-conflict-detection.md).

## Does a name collision break the agent?

Not necessarily, and the tool does not claim it does. The MCP specification scopes
name uniqueness to a single server and says aggregating clients **MAY** hit
collisions and **SHOULD** disambiguate. What a given client does — keep the first,
keep the last, namespace, or show both — is up to that client.

`agentcheckup` reports the collision and lets you decide. An earlier version of this
project asserted that one tool "becomes unreachable"; that was a guess, and it was
removed in 0.4.2.

## Can it predict which tool my model will pick?

No, and it does not try. Similarity is a property of the text, not a probability of
a model's choice. Measuring the latter needs a model-calling experiment with a
labelled set of near-duplicate tools; that experiment has not been run here.

## How accurate is it?

44 hand-labelled tool pairs (20 positive, 24 negative):

| | |
|---|---|
| precision | 0.952 |
| recall | 1.000 |

The labels are the author's. The one disagreement is a pair where the detector is
arguably right and the label strict. Reproduce with `python scripts/benchmark.py`.

## Does it need network access?

No telemetry, no API, no upload — your configuration never leaves the machine.
The only outbound traffic is the `initialize` / `tools/list` exchange with the
remote `url` endpoints your own config declares.

It *does* start the stdio servers your config declares, and those processes can
do whatever they were written to do. That is why these exist:

```bash
agentcheckup audit --dry-run   # print the commands, execute nothing
agentcheckup audit --no-spawn  # audit the config only, no tools, no conflicts
```

To introspect a single remote endpoint without writing a config, use
`agentcheckup scan --url https://example.com/mcp`.

## How do I use it in CI without failing on existing problems?

Record a baseline, then fail only on new findings:

```bash
agentcheckup audit --write-baseline .agentcheckup-baseline.json
agentcheckup audit --baseline .agentcheckup-baseline.json
```

Commit the baseline file. Regenerate it as you fix things, so the list only shrinks.

## Does it work with Chinese tool descriptions?

Yes, since 0.4.3. Before that, the tokeniser matched `[a-z0-9]+` only, so every
Chinese description produced an empty token set and two Chinese tools could never be
compared — silently, with no error.

Names are now split into character bigrams: `读取文件` → `读取`, `取文`, `文件`.

## Why is my server reported as unverified?

It did not answer `tools/list` within the timeout. Common causes: a missing
credential in the environment, a remote `url` endpoint that refused the request
(401/403, DNS, or timeout), a `type: sse` endpoint (legacy HTTP+SSE is not
supported), or a slow start.

The report separates this from "clean":

```
coverage: 2/3 server(s) inspected (67%), 1 unverified
```

An unverified server is not a clean server. Raise the timeout with `--timeout`, or
set `startup_timeout_sec` in a Codex config to give one server more room.

## Why are two servers in different clients not flagged as a conflict?

Because they are never loaded together. Cursor and Codex each read their own
config. The same tool name in both is reported as `AGT204` (info), not `AGT201`
(error). Within one client it is still an error.

Since 0.11.0 the same reasoning applies to soft description overlap (`AGT203`):
two tools from two *known, different* clients are not scored for soft overlap at
all, so they never produce an `AGT203` warning. If a client's name is unknown we
stay conservative and still check.

## Server coverage says 100% — why does it say `conflict analysis: partial`?

Coverage measures **server fetches**: every server answered `tools/list`. Conflict
analysis measures **what the algorithm could compare on those tools**. With a
large manifest, soft comparison can hit `--max-soft-pairs` (default 60,000) or a
collision group can exceed the 200-per-group output limit. Both are reported as
`conflict analysis: partial` rather than pretending the analysis was exhaustive.

Example when every server is reachable:

```console
coverage: 8/8 server(s) inspected (100%), 0 unverified
conflict analysis: partial
soft comparisons: 60,000 / 60,000
note: additional tool overlaps may not have been evaluated (soft comparison budget reached).
```

What to do: raise `--max-soft-pairs` if you want more soft coverage (it costs
time, roughly linearly in the budget), or fix the largest collision groups so
their tool names stop repeating. In CI, `--require-complete` turns an incomplete
analysis into exit code 1 (incompatible with `--no-spawn`).

## Does `--baseline` hide incomplete analysis or server failures?

No. Baselines filter only matching finding fingerprints. Coverage lines,
`AGT105` failures (unless themselves explicitly recorded in a baseline) and the
`conflict analysis:` / `conflict output:` status lines in text, JSON and SARIF
remain visible even when every finding is baselined. Config read failures
(`configs_failed` / `config_diagnostics`) are never baselined away either, and
`--require-complete` still fails on them.

## A config file is corrupt — why did the audit still say 100%?

It should not, and since the second 0.11.0 review round it does not. Server
coverage only counts servers from configs that could actually be read, so a good
config plus a corrupt one legitimately shows `coverage: 1/1 (100%)`. The missing
half is reported separately:

```console
configs: 1/2 config(s) loaded (1 failed)
config errors (not hidden by baseline):
    invalid_json: explicit (…/b.json) — config is not valid JSON (line 1, column 2)
  Grade A (provisional)   Score  90/100   2 info
  Result: INCOMPLETE — limited coverage or partial analysis; …
```

Statuses are `ok`, `empty` (a valid file with no servers — not a failure),
`not_found`, `permission_denied`, `encoding_error`, `invalid_json`, `invalid_toml`,
`invalid_root`, `tomllib_unavailable` (Python 3.10 has no `tomllib`) and
`read_error`. Messages never quote file contents or credentials. Candidate paths
that auto-discovery never found are not reported as broken.

## Does `--fail-on never` disable `--require-complete`?

No. They answer different questions. `--fail-on` gates on *finding severity*;
`--require-complete` gates on *whether the audit finished*. With
`--fail-on never --require-complete`, an unreadable config, an unverified/partial
server, or partial/disabled conflict analysis still exits 1. Without
`--require-complete`, `--fail-on never` exits 0 but the report is still labelled
provisional/incomplete. `--require-complete` cannot be combined with `--no-spawn`
or `--dry-run` (exit 2), because neither inspects tools.

## Two clients declare the same server — is that a conflict?

The physical server is probed once and belongs to both clients. Whether a *pair*
conflicts depends on whether the two client sets intersect: `shared` owned by
Codex CLI + Cursor versus `extra` owned by Cursor is a real Cursor collision
(`AGT201`, error), while Codex-only versus Cursor-only stays `AGT204` (info).
Unknown ownership stays conservative. The answer no longer depends on which
config file was read first.

## I upgraded and my baseline stopped matching some conflicts

Expected for three rules, once, in 0.11.0: `AGT202` and `AGT204` (pair orientation
is now canonical) and `AGT203` (the message no longer claims random choice).
`AGT201`, all tool rules, all config rules, `AGT004`, `AGT105` and `AGT205`
fingerprints are unchanged, and the `version: 1` file format is still read
correctly. Unmatched entries surface as *new* findings — the safe direction.
Review them, then refresh once with `--write-baseline` and commit. The tool never
rewrites your baseline and never matches by rule id or tool name alone.

## What is it not?

- Not a vulnerability scanner. No CVE checks, no advisory database.
- Not a proxy or gateway. It does not sit between your agent and the servers.
- Not a protocol validator. It does not check the handshake against the spec.
- Not runtime protection. It diagnoses a configuration; it does not enforce
  anything while the agent runs.

## Where do I report a bug?

[Issues](https://github.com/jiaqinq/agentcheckup/issues). For a false positive, the
most useful thing is the two tool names and descriptions with secrets removed —
that is enough to reproduce.
