# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Rule ids are permanent: once shipped, an id never changes meaning. New rules get
new ids, and removing a rule is a breaking change.

## [Unreleased]

Target release: **0.11.0 — Reliable and Bounded Conflict Analysis** (本地维护分支，尚未发布).
No rule IDs were renamed or removed; Python minimum stays 3.10; runtime dependencies stay zero.

### Fixed (third independent review round — final targeted fixes)

- **P0-1 — Python 3.10 test failures.** Two tests asserted `invalid_toml`
  unconditionally, while Python 3.10 has no stdlib `tomllib` and the product
  correctly reports `tomllib_unavailable` there. The assertions now derive the
  single correct expected status from the running interpreter
  (`invalid_toml` on 3.11+, `tomllib_unavailable` on 3.10) instead of a loose
  disjunction or skip. Product behaviour on both runtimes is unchanged; the two
  legitimate `tomllib`-only parse tests keep their existing 3.10 skips.
- **P0-2 — structurally invalid JSON/TOML content.** Valid JSON with a wrong
  shape (e.g. `{"mcpServers": []}`, `{"mcpServers": "oops"}`,
  `{"mcpServers": null}`, `{"mcpServers": {"bad": "oops"}}`,
  `{"mcpServers": {"bad": {"command": ["oops"]}}}`,
  `{"mcpServers": {"bad": {"url": {"test": 1}}}}`) was silently treated as
  `empty`/`ok` or crashed with `TypeError: unhashable type` in
  `ServerConfig.launch_identity`. Config loading now validates MCP block shapes,
  server declarations and the field types this project actually reads
  (`command`, `url`, `serverUrl`, `args`, `env`, `headers`, `env_vars`, `cwd`,
  `transport`, `type`, `startup_timeout_sec`), across `mcpServers`/`servers`/
  `mcp_servers`/`context_servers`, `mcp.servers`, `mcp.mcpServers`, the matching
  `projects.<cwd>.mcpServers` entry and Codex TOML. New diagnostic statuses
  `invalid_server_block`, `invalid_server_entry` and `invalid_field_type` carry a
  structured `issues` list with block/server/field and expected-vs-actual type —
  never raw values. Valid declarations in a mixed file are still audited while
  the file counts as failed; invalid declarations never enter launch identity,
  scope resolution, instance assignment or process start. `load_servers()` keeps
  returning valid servers only, and `ServerConfig.from_raw` no longer coerces
  malformed containers via `str()`.
- **P0-3 — camelCase URL credential parameters.** `_is_sensitive_param` lowercased
  names before looking for word boundaries, so `accessToken`, `refreshToken`,
  `idToken`, `clientSecret`, `authToken`, `bearerToken`, `sessionToken`,
  `privateKey`, `secretKey` and `APIKey`-style names were not masked. CamelCase /
  PascalCase / acronym boundaries are now split before normalisation, with a
  separator-free comparison for arbitrary mixed casing (`AcCeSsToKeN`). Existing
  forms (`token`, `access_token`, `api_key`, `authorization`, `signature`,
  `password`, `sessionid`) keep working, and `monkey`, `keyboard`, `keyframe`,
  `tokenization`, `page`, `limit`, `offset`, `model` remain readable. Query,
  fragment, failure reasons, dry-run, JSON, SARIF and baselines all share the same
  matcher; internal URLs and headers are unchanged.

### Fixed (second independent review round)

- **P0-1 — `audit --dry-run` printed raw remote URLs.** A config URL such as
  `https://example.invalid/mcp?token=…` was echoed verbatim, so query credentials
  reached the terminal. Dry-run now renders `redact_url(...)`, positional URL
  arguments are redacted too, and every failure reason returned by `_introspect`
  is scrubbed of URL credentials, header values and secret-looking `env` values
  before it can reach text/JSON/SARIF/baseline output. `redact_url` additionally
  handles `;`-separated query parameters, percent-encoded parameter names,
  percent-encoded fragments and duplicate parameters. The internal connection URL
  is never modified, and dry-run still starts no process and opens no socket.
- **P0-2 — unreadable configs were indistinguishable from empty configs.**
  `_load_json` swallowed `OSError` / `JSONDecodeError` / `UnicodeDecodeError` and
  returned `[]`, so a corrupt config plus a good one still reported
  `Coverage 1/1 (100%)` and exit 0 under `--require-complete --fail-on never`.
  Loading now returns a structured `ConfigLoadResult` with a `ConfigDiagnostic`
  (`ok`, `empty`, `not_found`, `permission_denied`, `encoding_error`,
  `invalid_json`, `invalid_toml`, `invalid_root`, `tomllib_unavailable`,
  `read_error`). Reports carry `configs_requested` / `configs_loaded` /
  `configs_failed` / `config_diagnostics`; server coverage semantics are unchanged.
  `--require-complete` fails on config read failures even with `--fail-on never`,
  and a config failure is non-zero in normal mode unless `--fail-on never`.
  Diagnostics never quote file contents or credentials, auto-discovered candidate
  paths that do not exist are not reported as broken, and no module-level state is
  shared between audits (`load_servers()` keeps its old signature and behaviour).
- **P0-3 — physical dedupe dropped client ownership and depended on input order.**
  `_dedupe()` kept only the first declaration of a launch spec, so `shared`
  declared in Codex CLI *and* Cursor plus `extra` in Cursor produced `AGT204`
  (info) for order A,B,C but `AGT201` (error) for B,A,C. Scope resolution now runs
  on declarations first, then identical launch specs are merged into one physical
  server that keeps **all** client labels (`ServerConfig.clients`,
  `ToolRef.clients`). Conflict context is decided by client-set intersection, so a
  server shared by Codex+Cursor really does collide with a Cursor-only server,
  disjoint client sets stay `AGT204`, unknown ownership stays conservative, and a
  physical server never conflicts with itself. Each physical spec is still probed
  exactly once (verified with a real local mock MCP server). Launch identity is
  now exact and case-sensitive — `args` and `url` are no longer lowercased — and
  includes `cwd` (newly supported) and `env_vars`; identity values are compared
  in-process only and never rendered.
- **P1-1 — instance keys could collide.** `fs, fs, fs#1` produced
  `fs#1, fs#2, fs#1`, silently overwriting one server's tools. Unique original
  names are now reserved first, duplicates take the next free `name#k`, and
  assignment order is deterministic (launch identity, not input order). Keys are
  assigned once after scope resolution, so tool data can never be re-keyed.
- **P1-2 — incomplete audits could still say "Ship it".** With 0/1 servers
  verified and conflict analysis disabled the report printed
  `Grade A / Score 100/100 / No findings. Ship it.` Audit conclusions now follow
  config completeness, server coverage, partial tool lists and conflict-analysis
  status: incomplete results are labelled `Grade X (provisional)` with an explicit
  `Result: INCOMPLETE` line and never print `Ship it` / `Fully verified`.
  `not_applicable` (fewer than two servers) and baseline-filtered clean runs get
  their own wording. Unexecuted checks are never scored as user config errors.
  JSON adds `analysis_complete`, `provisional`, `completeness_reasons` and the
  config fields; SARIF adds the same under `runs[0].properties`. Baselines still
  only filter findings.
- **P1-3 — candidate generation did real work outside every budget.** Buckets of
  disjoint known clients were skipped *before* the work counter, so 4,000 tools
  sharing one name token across 4,000 clients cost ~0.5 s (8,000: ~2.1 s) while
  scoring nothing. Postings are now indexed by client compatibility: a known
  client only visits its own buckets plus unknown-ownership buckets, and disjoint
  clients perform zero bucket/pair scans (8,000 tools: 2.094 s → 0.063 s, linear).
  `ConflictAnalysisStats` now distinguishes `soft_bucket_visits`,
  `soft_candidate_visits`, `soft_unique_candidates`, `soft_skipped_candidates`,
  `soft_findings_emitted`, `soft_work_budget` and `soft_truncation_reason`
  (`scoring_budget` vs `work_budget`), and the report prints both budgets
  separately. The normalised-name phase iterates server slices structurally
  instead of spinning over same-server pairs inside a quadratic inner loop.
  `max_pairs` keeps its public meaning (actual scorings); no valid candidate is
  dropped and truncated work is never reported as `complete`.
- **P1-4 — the isolation assertion was never collected.**
  `test_environment_is_isolated_from_real_user_configs` lived in
  `tests/conftest.py`, which pytest does not collect. It moved to
  `tests/test_isolation.py` (plus checks for all six home/config variables,
  subprocess inheritance and the non-loopback socket guard). The four
  `severity is passed indirectly for this rule` skips in `tests/test_registry.py`
  were replaced by real runtime severity assertions for AGT201–AGT204; no check
  was deleted or weakened. Suite: 373 passed / 4 skipped → 485 passed / 0 skipped.

### Added (second independent review round)

- `discovery.load_config()` / `ConfigLoadResult` / `ConfigDiagnostic`;
  `ServerConfig.cwd`, `ServerConfig.clients`, `ServerConfig.launch_identity`,
  `ServerConfig.client_set`; `ToolRef.clients`; `StdioSession(cwd=...)`.
- `Report.analysis_complete`, `Report.provisional`, `Report.completeness_reasons`
  and the four config-completeness fields (all additive; existing JSON/SARIF keys
  and `load_servers()` / `detect_conflicts()` signatures are unchanged).
- `scripts/perf_matrix.py --suite round2` with scenarios A–G from the review
  (disjoint clients, single server, identical names, identical schemas, mixed
  known/unknown clients, duplicate candidates, per-rule caps) at 500–8,000 tools,
  recording operation counters, truncation reason, timing and traced peak memory.
- Regression tests: `tests/test_url_config_integrity.py`,
  `tests/test_report_completeness.py`,
  `tests/test_multiclient_dedupe_and_keys.py`, `tests/test_work_budget.py`,
  `tests/test_isolation.py`.

### Baseline compatibility (verified across versions)

`version: 1` baseline files written by 0.10.0 / 0.10.2 / 0.11.0-round1 are all
readable by this tree, and non-conflict fingerprints (tool rules, config rules,
`AGT004`, `AGT105`, `AGT205`) are unchanged. `AGT201` fingerprints are unchanged
too. Three conflict rules changed fingerprint in 0.11.0 and are **stable again**
in this round: `AGT202`/`AGT204` because pair orientation is now canonical, and
`AGT203` because the message no longer claims random choice. Old entries for those
rules simply stop matching and surface as new findings — nothing is matched
coarsely by rule id or tool name, and no user baseline is rewritten automatically.
See the migration steps in `README.md` and `docs/faq.md`.

### Fixed

- **Cross-client soft conflicts (AGT203):** tools from two known, different clients
  (e.g. Codex CLI and Cursor) are never scored for `AGT203`. Previously
  `_soft_candidates` only filtered scopes in phase 3, so `read_document` in Codex
  and `fetch_document` in Cursor produced a `WARNING` although they never reach
  one model. Unknown client labels keep the conservative comparison; cross-client
  exact/normalised names remain `AGT204` (info); scope semantics (`AGT205`) and
  different-server collisions across scopes are unchanged.
- **Soft budget semantics (`max_pairs` / `--max-soft-pairs`):**
  - `max_pairs` now bounds *actual* soft similarity scorings, not entries in
    `seen`. Same-server, cross-client, shadowed-scope and already-grouped
    (`AGT201`/`AGT202`) pairs no longer consume the budget.
  - Previously `max_pairs=0` (and negative budgets) still yielded and scored one
    pair; `0` now performs zero soft scorings while keeping exact and normalised
    conflicts, and negative values raise `ValueError` (CLI exit code 2).
  - Previously same-server pairs were added to `seen` and skipped via `continue`
    *before* the budget check: 2,000 same-server tools sharing one name token with
    `max_pairs=10` enumerated all ~2M pairs (measured 0.525 s wall / 172.08 MiB
    traced peak on Python 3.12 Windows). Postings are now grouped by
    `(client, server)` so incompatible buckets are never expanded, and a separate
    candidate work budget `max(8 * max_pairs, 4096)` bounds both `seen` size and
    enumeration checks, marking `soft_analysis_truncated` if hit.
  - Pairs from phases 1 and 2 are no longer re-scored in phase 3.
- **Per-group output limit (`MAX_PER_GROUP = 200`):**
  - Previously `if len(conflicts) >= MAX_PER_GROUP` used the *global* finding
    count (so once any group reached 200, later groups emitted 1 finding and
    broke), and phase 2 (`AGT202`) had no group cap at all (72 distinct raw names
    with one signature emitted 2,556 `AGT202`s).
  - Now each rule within each group has its own limit (`AGT201` and `AGT204`
    independent; `AGT202` and `AGT204` independent). Cross-client info never
    starves same-client errors and one group never starves another.
  - Counting is by unique emitted findings; deduplicated/skipped pairs do not
    consume slots. Peek-one-ahead avoids false `truncated` at exactly 200 items,
    and capped `AGT201` pairs never resurface as `AGT202` or `AGT203`.
- **Empty normalised signatures:** `by_signature` now skips empty token sets, so
  `a` vs `b`, `1` vs `2`, `_` vs `-` no longer emit `AGT202`. Identical spellings
  still emit `AGT201`, and single-character CJK names (`中` vs `文`) still work.
- **Determinism:** refs are canonically ordered, equal-frequency tokens are sorted
  with `(count, token)`, bucket iteration is sorted, and pair direction and
  output tie-breaking are canonical. Previously reversing input order could flip
  `A <-> B` to `B <-> A` and change a finding's fingerprint, and equal-length
  token ties depended on set insertion/hash order.
- **Explanation wording:** AGT203 no longer claims "the model picks between them
  at random"; it now says similar tool names and descriptions may make tool
  selection ambiguous. Docstrings/comments on `_same_object` and `is_ambiguous`
  now describe the actual shared-token test rather than head-noun extraction.
  The similarity formula itself was kept unchanged after evaluating alternatives
  on the original 44 pairs and a separate frozen synthetic set (last-token-only
  dropped original recall from 1.000 to 0.900; an opposite-verb guard gave no
  measurable gain).

### Added

- `analyze_conflicts(refs, *, threshold=0.55, max_pairs=60_000, soft_enabled=True)`
  returning `(list[Conflict], ConflictAnalysisStats)`; `detect_conflicts(...)`
  keeps its exact signature and `list[Conflict]` return type.
- `ConflictAnalysisStats` (`soft_analysis_enabled`, `soft_pair_budget`,
  `soft_pairs_scored`, `soft_analysis_truncated`, `group_output_truncated`,
  `truncated_groups`, `status` in `complete` / `partial` / `disabled` /
  `not_applicable`):
  - Text: `conflict analysis:` and `soft comparisons:` lines (plus explicit
    notes when soft budget or group output is truncated) printed independently
    of `coverage:`.
  - JSON: additive top-level `conflict_analysis` field on audit reports (all
    existing fields preserved; non-audit `scan`/`config` JSON unchanged).
  - SARIF: `runs[0].properties.conflictAnalysis` metadata — no synthetic
    vulnerability results are created.
- CLI flags on `audit`: `--max-soft-pairs N` (default 60,000; `0` disables soft
  scoring only; negative rejected with exit code 2) and `--require-complete`
  (off by default; exits 1 with existing `EXIT_FINDINGS` when a server is
  unverified/partial or conflict analysis is `partial`/`disabled`; incompatible
  with `--no-spawn`/`--dry-run`, which exits 2). Both also work via the GitHub
  Action `args` input without changing `action.yml`.
- Independent synthetic regression fixture
  (`tests/fixtures/conflict_regression_synthetic.json`, marked `synthetic: true`)
  and `scripts/benchmark.py --suite {original,synthetic,all}` with `--json` and
  separate pairwise-similarity vs multi-client-context metrics.
- `scripts/perf_matrix.py`: subprocess-isolated performance/memory matrix with
  wall-time timeout and RSS watchdog, measuring timing without tracemalloc and
  peak Python traced memory separately.

### Compatibility / migration notes

- Baseline files (`version: 1`) and `Finding.fingerprint` formula are unchanged,
  and non-conflict fingerprints are unaffected. Fingerprints of some existing
  conflict findings change because of canonical pair orientation and the AGT203
  wording fix; refresh once with `--write-baseline` after reviewing.
- `GitHub Action` inputs/outputs, `pyproject.toml` `requires-python`, default
  scores and default exit codes are unchanged. Baseline suppression never
  suppresses analysis status or coverage information.

## [0.10.2] - 2026-11-24

### Fixed — credentials in URLs, and remote handshake edge cases

- Masks credentials wherever a URL is displayed: report sources (including
  `scan --url`), failure reasons and `--dry-run` output. Query parameters whose
  names look like tokens/keys/secrets and `user:password@host` are replaced with
  `<redacted>`. The unmasked URL is still used for the actual request.
- Rejects non-HTTP URL schemes with a clear reason instead of letting `urllib`
  produce a confusing error.
- Accepts SSE replies whose JSON-RPC `id` is a string when we sent a number.
- `scan --url` now takes `--timeout` (default 30 seconds), like `audit`.
- 401/403 failures now say where to put the credential (`headers`).
- Loopback endpoints (`localhost`, `127.0.0.1`, `::1`) bypass a system HTTP
  proxy. With a proxy configured, a local MCP server was being sent through it
  and failed with a 502 instead of being reached directly.

## [0.10.1] - 2026-11-13

### Added — `scan --url`, and clearer remote failures

- `agentcheckup scan --url <endpoint>` lints one remote manifest without a
  config, matching `scan <file>` and `scan --cmd`.
- Configs that declare `type: sse` (the deprecated HTTP+SSE transport) are now
  reported as `AGT105` with an explicit reason instead of being sent a
  Streamable HTTP request that fails confusingly. `http` and `streamable-http`
  are accepted; an absent `type` still defaults to Streamable HTTP.
- `AGT105`'s hint now names the URL and headers for a remote server, and the
  command for a stdio one.
- `_dedupe` includes the declared transport in server identity.
- New [remote MCP servers](docs/remote-mcp-servers.md) page: what is read, how
  `headers` are handled, and what is deliberately not supported (legacy SSE,
  interactive OAuth, custom trust stores).

No rule ids were added or changed. 38 rules.

## [0.10.0] - 2026-11-13

### Added — remote (URL) MCP servers are now actually checked

A server declared with `url` was previously recorded as *"remote server (url);
cannot be introspected over stdio"*. It still counted toward `server_count`, so
the coverage line made it look inspected while none of its tools had been read.
That was the last place where the report could imply "clean" without evidence.

- **Streamable HTTP introspection.** `HttpSession` performs `initialize`, then
  pages through `tools/list`, using only `urllib`. Zero runtime dependencies.
- Handles both `application/json` and `text/event-stream` responses, echoes the
  `Mcp-Session-Id` the server issues, and follows `nextCursor` with the same
  page/tool caps as the stdio client.
- Auth failures (401/403), DNS/connection failures, timeouts, non-JSON bodies and
  JSON-RPC errors each become a distinct `AGT105` reason instead of one generic
  message.
- `ServerConfig` reads a `headers` map for remote servers. Header **values** are
  never printed; `--dry-run` shows names only, consistent with `env`.
- `_dedupe` now includes headers in server identity: two remote entries can share
  a URL and still be different backends.
- `--dry-run` labels URL servers `(http)` and lists header names; `--probe` and
  the startup notice now say "probe" rather than "start", because a URL is
  fetched rather than spawned.

No rule ids were added or changed. 38 rules.

### Changed — removed duplicated helper definitions

`engine.py` defined `_scope_findings` twice, and `cli.py` defined
`DEFAULT_TIMEOUT`, `_child_env` and `_server_timeout` twice. The copies were
identical, so behaviour was unaffected, but the second definition silently
shadowed the first. Each now has one definition.

## [0.9.0] - 2026-11-09

### Fixed — scope was being treated as client

A client with both a user-level and a project-level config had those two files
counted as two different clients. `project .mcp.json` was a "client" distinct from
`Claude Code`, so a server named `filesystem` in both was reported as
*"Separate clients, separate configs: they are never loaded together."* That is
false: it is one client, and one of the two entries shadows the other.

- `ServerConfig` and `ToolRef` now carry `scope` (`user` / `project` / `local`)
  separately from `client`, and the three project-level locations map to the
  client that actually reads them.
- **Claude Code precedence is applied.** Its documentation states the order —
  Local > Project > User — and that a duplicate name is "connected to once, using
  the definition from the highest-precedence source". The losing entry is now
  dropped before the manifest is built, so it is neither spawned nor counted.
- **Cursor and VS Code are not resolved, on purpose.** Both read a user and a
  workspace file; neither documents a rule for a duplicate name. Guessing would
  either hide a collision or invent one, so the pair is reported as `AGT205`
  (info) and the message says the rule is undocumented.

### Fixed — every project's local servers were loaded at once

`~/.claude.json` stores per-project `mcpServers` under `projects`, and all of them
were loaded into one audit, with the server names prefixed by directory name to
keep them apart. Only the entry matching the working directory applies — that is
what local scope means — so only that one is read now, and the prefix is gone.

### Fixed — SARIF pointed at a path no consumer could resolve

`artifactLocation.uri` is typed `uri-reference` in the SARIF schema, and a Windows
path is not one: `tests\fixtures\bad_tools.json` has backslashes, which a URI
does not allow. GitHub code scanning cannot map such a result to a file, which is
the only reason to emit SARIF at all. Paths are now POSIX-style and relative to
the working tree; absolute paths outside it keep their file name.

Reports that did not come from a file (`audit` says "3 config(s)") used to put
that sentence in the URI. They now use a placeholder artifact name.

The empty `fixes: []` array is gone too. A fix has to name edits to a file, and
this tool never edits one; the remediation text lives in `properties.hint`.

### Added

- **`AGT205`**: same server name at two scopes of one client. 38 rules now.
- The action self-test now uploads its SARIF to code scanning as well, under its
  own category. CI already uploaded from the Linux self-lint job, and that is
  exactly why the Windows URI defect survived: every upload until now came from a
  runner where paths already use forward slashes.

## [0.8.1] - 2026-11-08

### Fixed — Codex servers were starting without their environment

Codex CLI declares two things this loader did not understand, both found by
copying a real `~/.codex/config.toml` into the repository (read-only on the
original; the copy was deleted after inspection and is gitignored).

- **`env_vars`** is a list of environment variable **names** to inherit from the
  parent process — not a table of values, and disjoint from `env`. Ignoring it
  meant a server that expects its API key from the environment started without
  it, then failed for a reason the report could not explain.

  Names are resolved at spawn time and never stored, logged or rendered: the dry
  run prints `--api-key <redacted>` and the report only ever shows names.

- **`startup_timeout_sec`** is a per-server deadline the client itself respects.
  It is now the default for that server when `--timeout` is not given, instead of
  every server sharing one global 25s.

### Fixed

- The TOML path did not record which client a server came from, so Codex servers
  were treated as client-unknown and got the strict `AGT201` treatment instead of
  `AGT204`.

### Added

- `tests/fixtures/codex_config.toml`: the real config *structure* with fake
  values, plus 16 tests. No real path, key or token is stored in the repository.

## [0.8.0] - 2026-11-08

### Fixed — cross-client name clashes were reported as runtime collisions

Cursor and Codex each load only their own config. When both declare a server
called `filesystem` with different commands, the two survive deduplication (they
are different launch specs) and then produced an **`AGT201` error** — "the client
keeps one and the other is unreachable". Nothing ever loads both lists at once,
so that was a false positive on the most common multi-client setup.

Servers now record which client declared them, and a name clash across clients is
reported as **`AGT204` (info)** instead:

```
AGT204  Tool name 'read_file' exists in both 'Cursor' and 'Codex CLI'.
        Separate clients, separate configs: they are never loaded together.
```

The same applies to normalised clashes (`readFiles` vs `read_files`).

When the client is unknown — a bare `--config` file, or a config found without a
label — the strict answer (`AGT201`) is kept. Better to warn twice than to
downgrade a real collision because a label was missing.

This is worth acting on only if you run a proxy that merges several clients into
one tool list; then the collision is real and `AGT204` is your warning that it
exists.

### Added

- `AGT204`, and a `client` field on `ServerConfig` / `ToolRef`.
- A sandboxed multi-client test: a temporary home and appdata, two client
  configs, no real config read or written.

## [0.7.0] - 2026-11-08

### Added

- **`--baseline PATH` / `--write-baseline PATH`.** Record today's findings, then
  fail only on what appears afterwards:

  ```console
  $ agentcheckup audit --write-baseline .agentcheckup-baseline.json
  agentcheckup: recorded 8 finding(s) in .agentcheckup-baseline.json

  $ agentcheckup audit --baseline .agentcheckup-baseline.json
  baseline: 8 known finding(s) withheld
  Grade A    Score 100/100   clean
  ```

  This is the difference between a tool you try once and a tool you put in CI.
  The first run on a real repository finds things that predate you; failing the
  build on all of them means nobody turns it on.

  The fingerprint is built from `rule`, `tool`, `where` and the message, and
  **deliberately excludes severity**: escalating a rule must not orphan every
  baseline entry. The file is plain JSON and lists the findings it suppresses, so
  a reviewer can see what was accepted rather than trusting an opaque hash.

  An unreadable or malformed baseline is a usage error (exit 2), not a silent
  no-op — a baseline that fails to load would otherwise re-enable every finding
  and the first anyone notices is a red build.

## [0.6.0] - 2026-11-08

Two controls for the audit. Both are additive: the default run behaves exactly as
it did in 0.5.1.

### Added

- **`--client NAME`** narrows discovery to the clients you care about
  (repeatable, case-insensitive substring): `--client cursor --client codex`.
  Useful when you have five editors installed and only want to audit two. An
  unmatched name is a usage error rather than a silent empty report.

- **`--probe`** is an explicit acknowledgement that servers in your config will be
  started. Today it only silences the new notice; it exists so that a future
  version can require it without surprising anyone. The migration path is:
  announce now, require later.

  ```console
  $ agentcheckup audit
  agentcheckup: starting 3 server(s) from your config. Pass --probe to
  acknowledge, --dry-run to see the commands, or --no-spawn to audit the config
  only.
  ```

### Unchanged on purpose

The default still starts servers. Making that opt-in is a breaking change for
every existing script, and it was deliberately left for a version that can carry
a deprecation cycle.

## [0.5.1] - 2026-11-07

Three defects from a second source audit. All were reproduced with a mock server
before being fixed; none came from a user report, because there are no users yet.

### Fixed — the timeout was decorative

`StdioSession` stored `self.timeout` and never read it. `_read_until` called
`self.proc.stdout.readline()`, which blocks forever on a server that holds the
pipe open and never answers. **`--timeout 5` did nothing**: a stalled server hung
the whole audit until the process was killed by hand.

Reads now happen on a background thread into a queue, so the timeout is a real
deadline. One deadline covers `initialize` and every page of `tools/list`, so a
server cannot buy itself extra time by answering each request slowly. A timeout
raises `LoadError` — it is never reported as "this server has no tools". Teardown
terminates, waits 1.5s, then kills, so no orphans are left behind.

Reproduced against `tests/fixtures/mock_mcp.py` in four modes: never reads
(`hang-start`), never answers `initialize` (`hang-init`), never answers
`tools/list` (`hang-list`), writes half a JSON line and stops (`partial-json`).

### Fixed — `tools/list` pagination was ignored

`list_tools()` sent one request and returned `result["tools"]`. Servers that page
— which the spec supports — had every page after the first silently dropped. The
audit then reported conflicts over an incomplete manifest.

`nextCursor` is now followed, pages merged, and a repeated cursor raises instead
of looping. Page and tool counts are capped, and a capped listing sets
`partial_reason` so a partial result is never presented as a complete one.

### Fixed — two servers that only shared a name collided

- `_dedupe` keyed identity on `(command, args, url)` and ignored `env`. Two
  entries with the same command pointed at different backends by environment
  variable were merged and one vanished from the audit. `env` is now part of the
  identity, compared in-process and never rendered, so nothing secret is hashed
  or printed.
- `tools_by_server` was keyed by the bare server name. When two configs both
  declared `filesystem`, the second assignment overwrote the first: its tools
  disappeared and no collision between the two could be found. Servers now carry
  an instance key (`filesystem#1`, `filesystem#2`) and occupy separate slots.

### Fixed — a skipped config was silent

`_load_toml` returned `[]` when `tomllib` was missing, which is every Python 3.10
install. A Codex user on 3.10 saw zero servers and no explanation. The skip is now
recorded and printed to stderr with the reason, so "no servers found" and "I could
not read your config" are distinguishable. Unreadable or malformed TOML is
reported the same way.

The zero-dependency promise still holds: this reports the limitation instead of
pulling in `tomli`.

### Added

- Coverage distinguishes **partial** from unverified: a server that answered but
  whose listing was cut short is reported as partial, with an `AGT105` finding
  saying which collisions went unchecked.

## [0.5.0] - 2026-11-07

Two correctness defects against the specification, and one algorithmic one.
All three were found by auditing the source against the spec, not by a report.

### Changed

- **`AGT001` now follows the specification instead of a guess about it.** The
  spec says tool names SHOULD be 1–128 characters of `[A-Za-z0-9_.-]`. The rule
  enforced `[A-Za-z0-9_-]{1,64}` as an **error**, so it flagged `admin.tools.list`
  — a name the spec itself uses as an example — and rejected any name of 65–128
  characters. It is now a **warning** covering the spec's charset and length,
  because SHOULD is not MUST.

- **`AGT201` now requires byte-identical names.** The spec says names SHOULD be
  treated as case-sensitive, so `Read_File` and `read_file` are distinct tools.
  They are still worth flagging, but as `AGT202` — a portability risk — not as an
  unreachable duplicate.

### Fixed

- **camelCase and PascalCase names were never split into words.** `name_tokens`
  lowercased first, so `readFiles` became the single token `{readfile}` while
  `read_files` became `{read, file}`. The two spellings of the same tool could
  never match, at any threshold. Names are now split on camel boundaries,
  including acronym runs (`parseHTML` → `parse`, `html`).

- **`detect_conflicts` materialised every pair before filtering.**
  `list(combinations(refs, 2))` allocated 12.5M tuples at 5,000 tools — 763 MiB
  measured — and only then applied the `max_pairs` guard. Exact and normalised
  collisions are now found by grouping, which is O(n); the soft phase enumerates
  candidates from a token index under a budget, rarest tokens first.

  Measured (`scripts/perf.py`), 5,000 tools: **763 MiB → 8 MiB** peak, with a
  planted hard collision still reported at every size tested (50/200/1k/5k).

### Added

- **`--dry-run`** prints the exact command line for every server that *would* be
  started, then exits without executing anything. Credentials are masked
  (`--api-key <redacted>`) so the preview can be pasted into an issue. The
  default behaviour is unchanged — this is an opt-in way to look before you leap.
- **Coverage reporting.** The report now states how many configured servers were
  actually inspected, and how many are unverified:
  `coverage: 2/3 server(s) inspected (67%), 1 unverified`. A server that never
  answered is not a clean server, and the two no longer look alike. Present in
  text, JSON (`servers_inspected`, `servers_unverified`, `coverage`) and unchanged
  in SARIF.

### Known limits

- The soft phase is capped by `max_pairs` (default 60,000 candidate pairs). On a
  manifest large enough to hit the cap, low-similarity overlaps beyond it are not
  scored. Hard and normalised collisions are never truncated.
- `MAX_PER_GROUP` caps findings for one name shared by many servers at 200.

## [0.4.2] - 2026-11-07

Three claims the tool made that it had not earned. All were found by an external
review of the README and the report text, not by a bug report.

### Fixed

- **`AGT201` no longer asserts what the client does.** The hint said "the client
  keeps one and the other is unreachable". No client was ever tested; the
  behaviour differs between clients and some namespace the tools instead. The
  message now says the call can reach either one and that clients resolve it
  differently, which is true without a test.
- **README no longer claims "No network calls, ever."** agentcheckup makes none
  of its own, but `audit` starts every server in your config, and those processes
  can do whatever they were written to do. The claim now names that boundary and
  points at `--no-spawn`.
- **README said 27 config locations; there are 26.** Both languages.

## [0.4.1] - 2026-11-07

Both fixes came out of an external fact-check of the project, not from a bug
report: the repository has no users yet, so nothing surfaced them in the field.

### Fixed

- **`AGT105` was used by two unrelated rules.** "Server did not return a tool
  list" (suite) and "Remote server uses plain HTTP" (config) shared the id, with
  different severities. Rule ids are the tool's public API — people put them in
  suppression lists — so two checks under one name is worse than either check
  being wrong. The config rule is now `AGT108`; `AGT105` keeps the meaning every
  document and the README already gave it.
- **README pointed the GitHub Action at `@v0.3.0`**, a tag that no longer exists.
  Anyone copying the snippet got a resolution failure. Now `@v0.4.1`.
- `docs/rules.md` listed `AGT105` twice and described the suite rule as a
  warning when it had been downgraded to info.

### Added

- `tests/test_registry.py`: ids are unique across all three registries, well
  formed, and — for every rule that constructs its own `Finding` — the severity
  emitted matches the severity registered. That last check is the one that would
  have caught the duplicate before it shipped.

## [0.4.0] - 2026-11-07

Calibration release, driven by the first run against real servers rather than
fixtures. Installing `mcp-server-fetch`, `mcp-server-git` and `mcp-server-time`
and auditing all three produced **Grade F, 0/100, 89 findings across 18 tools**.
A tool that scores the official reference implementations zero is a tool nobody
trusts, so the scoring and the report both changed.

### Changed

- **Score is normalised per tool.** Budget is 20 points per tool; a flat
  subtraction punished manifests for being large and scored the official servers
  0/100. Calibrated against four real inputs: clean 100, official servers 87,
  a collision-plus-token config 79, deliberately broken 36.
- **Info findings are capped at 10 points total.** `AGT022` fired on 18 of 18
  official tools and `AGT023` on 17 of 18 — a rule that fires on everything is a
  preference, not a defect, and charging one point each buried the two findings
  that mattered.
- **Repeated findings collapse.** Twelve tools missing parameter descriptions now
  print as one line naming all twelve instead of twelve near-identical blocks.
  Info findings are summarised one line per rule. The official-server report went
  from 40 lines to 18.
- **`AGT011` (short description) is now `info`.** Short is a nudge; *missing* is
  `AGT010`'s error.
- **`AGT105` (server did not return a tool list) is now `info`.** It means "not
  checked", not "your config is wrong" — it fired on a machine without `npx` and
  dragged the score down for an environment issue.
- **`AGT107` (plaintext credentials) is now `warning`.** It was `info`, which
  under the new model made a stored token cost nothing.

### Added

- `tests/test_scoring.py`: score calibration, per-tool normalisation, info cap,
  and aggregation behaviour, including the "12 findings print as one block" case.
- README section documenting the score model with the four calibration inputs.

### Notes

- Conflict detection produced **zero false positives** across the 18 real tools
  from the three official servers. *(Corrected in 0.4.4: that measurement was
  vacuous — those 18 tools contained no conflicts, so there was nothing to get
  wrong. A real benchmark replaced it.)*

## [0.3.0] - 2026-11-07

Distribution release. The tool worked; nobody could reach it from CI.

### Added

- **GitHub Action** (`action.yml`). Installs from its own checkout, so pinning
  the action version pins the tool version and a PyPI release is not required.
  Inputs: `config`, `fail-on`, `min-score`, `sarif-file`, `args`. Outputs:
  `score`, `grade`, `findings`, `exit-code` — published even when the gate fails,
  so a workflow can gate on score without parsing the log.
- `--json-out PATH` and `--sarif-out PATH`. One run now yields the human report,
  machine-readable JSON and SARIF, instead of re-spawning every server to get a
  second format.
- Config discovery covers **27 paths**: Claude Desktop, Claude Code, Cursor,
  VS Code, Cline, Roo Code, Kilo Code, Windsurf, Zed, Codex CLI, Continue, plus
  project-local files.
- VS Code's `mcp.servers` nesting and Zed's `context_servers` key are read.
- Codex CLI's TOML config is parsed via `tomllib` on Python 3.11+, and skipped
  rather than adding a dependency on 3.10.
- `docs/github-action.md`.

### Changed

- Cline, Roo Code and Kilo Code paths are generated for every editor flavour on
  every OS. Previously they were hardcoded Windows-only, so macOS and Linux users
  got no Cline coverage at all.

### Fixed

- `discover()` walked a hardcoded Windows branch for extension paths; it now
  derives from one platform table.

## [0.2.0] - 2026-11-07

Repositioned from "MCP manifest linter" to "agent setup doctor". The manifest
rules were already there; what was missing was the one question no other tool
answers: *what happens when five servers are loaded at once?*

### Added

- **Cross-server conflict detection** (`AGT201`–`AGT203`). Hard name collisions,
  normalised-name collisions, and description overlap between tools from
  different servers. No embeddings, no network — token Jaccard with a shared-head-
  noun guard to keep the false-positive rate usable.
- **`agentcheckup` with no arguments** now audits everything it can find: Claude
  Desktop, Claude Code (including per-project `mcpServers`), Cursor, Windsurf,
  Cline, and project-local `.mcp.json` / `.cursor/mcp.json` / `.vscode/mcp.json`.
- **`audit` subcommand** with `--config`, `--no-discover`, `--no-spawn`, `--timeout`.
- `AGT105` for servers that fail to start or cannot be introspected over stdio.
  Reported and skipped, never fatal.
- `StdioSession` accepts an argv list and an `env` dict, so servers are launched
  without shell quoting (which matters on Windows) and with the environment their
  config declares.
- `discovery` module with config discovery and Claude Code's nested project layout.
- Report splits findings into **CONFLICTS** and **RISKS** sections for `audit`.

### Changed

- Renamed from `mcplint` to `agentcheckup`; rule prefix `MCP` → `AGT`.
- `Report` carries `server_count`; JSON output includes it.
- The text header for `audit` reports servers, tools and tokens on one line.

### Fixed

- Plural stemming treated `files` as an `-es` plural and produced `fil`, so
  `read_file` and `read_files` were not recognised as the same word.
- Conflict scoring was name-weighted enough that two tools with 71% description
  overlap scored 0.543 and slipped under a 0.55 threshold. Description overlap is
  now a primary signal, because that is what the model actually reads.

## [0.1.0] - 2026-11-07

First release. 32 rules, three output formats, two input modes.

### Added

- `scan` for saved manifests (`{"tools": [...]}`, a bare list, a JSON-RPC
  `result.tools` envelope, or a session log with `messages`) and for live stdio
  servers via `--cmd`.
- `config` to audit MCP client config files (`mcpServers`, `servers`,
  `mcp_servers`).
- `rules` to list every rule with its id and severity.
- 32 rules across naming, documentation, schema, safety, injection, and config.
- Output formats: `text`, `json`, `sarif` (SARIF 2.1.0 for GitHub code scanning).
- `--fail-on error|warning|info|never` and `--min-score N` for CI gates.
- Manifest token estimation, reported on every run.
- Zero runtime dependencies. Python 3.10+.
