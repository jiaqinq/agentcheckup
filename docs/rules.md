# Rule reference

Every rule has a stable id. Ids are never reused or renumbered; a suppression or
a CI threshold that worked in 0.1.0 keeps working in 1.0.

Severity ladder:

| Severity | Means | Score impact |
|---|---|---|
| `error` | Will break a run, or endangers the host | 10 points |
| `warning` | Likely to cause wrong behaviour | 3 points |
| `info` | A human should decide | 1 point, capped at 10 total |

The budget is 20 points per tool, so score reflects finding *density* rather than
manifest size. Info findings are capped because a rule that fires on nearly every
real tool expresses a preference, not a defect.

Grade: A ≥ 90, B ≥ 80, C ≥ 70, D ≥ 60, F < 60.

---

## Naming

### AGT001 · warning · Tool name is outside the characters the spec suggests
The specification says names **SHOULD** be 1–128 characters of `[A-Za-z0-9_.-]`
and **SHOULD NOT** contain spaces or commas. SHOULD, not MUST — so this is a
warning, not an error.

Dots are allowed: `admin.tools.list` is an example the spec itself uses. The
first version of this rule enforced `[A-Za-z0-9_-]{1,64}` as an error and
therefore flagged a legal name as broken. Anything outside the set is still a
portability risk — strict clients reject it and lenient ones mangle it, which
surfaces later as a "tool not found" the model cannot recover from.

### AGT002 · info · Tool name is not snake_case
Mixed `readFile` / `read_file` / `ReadFile` in one manifest makes near-duplicate
names harder to tell apart. The model sees them all at once.

### AGT003 · info · Tool name repeats the server/domain name
`github_get_issue` inside the `github` server pays for the prefix on every
request; the client already namespaces by server. Uses a closed list of known
prefixes — a length heuristic produced too many false positives to be useful.

### AGT004 · error · Tool name is duplicated
Clients keep one and drop the rest, non-deterministically. Which one survives is
an implementation detail you should not be betting on.

---

## Documentation

### AGT010 · error · Tool has no description
The tool still appears in the manifest and can still be called. Selection becomes
a coin flip against every other tool.

### AGT011 · info · Tool description is too short
Under ~40 characters there is no room for *when* to use it or *what* it returns.

### AGT012 · info · Description never says when NOT to use the tool
Disambiguation is what separates a reliable tool set from a lucky one. One clause
is enough: *"Use this only for public repos; prefer `get_private_repo` for
authenticated access."*

### AGT013 · warning · Input parameters are undocumented
Each undocumented parameter is a decision the model makes blind — and a likely
retry loop.

### AGT014 · info · Description does not state the return shape
The model plans the *next* call from what it expects back. *"Returns a JSON array
of {id, title}"* is worth more than another sentence about parameters.

---

## Schema

### AGT020 · error · `inputSchema` is not an object schema
MCP tool arguments are always a JSON object. `{"type": "array"}` or a missing
`type` breaks strict client-side validation.

### AGT021 · warning · `required` references an undeclared property
Every call fails validation before it reaches your server.

### AGT022 · info · Schema allows undeclared properties
Models invent extra keys when the schema permits it. `additionalProperties:
false` turns a silent wrong-argument bug into a visible validation error.

### AGT023 · info · String parameter has no `enum` / `format` / `pattern`
Free-form strings are the main source of retry loops. If the value space is
finite, say so.

### AGT024 · info · Array parameter has no `maxItems`
One call can blow the context window, and the failure arrives as a truncation
error far from the cause.

### AGT025 · warning · Parameter name is ambiguous
`data`, `value`, `arg`, `input`, `options`. The model has to infer the shape from
the type alone — exactly where hallucinated payloads come from.

---

## Safety

### AGT030 · warning · Destructive tool does not declare `destructiveHint`
Hosts cannot ask "are you sure?" for a tool that does not admit it is risky.

### AGT031 · warning · `readOnlyHint` contradicts the tool name
A wrong `readOnlyHint: true` is worse than no hint: hosts use it to skip
confirmation and to parallelise calls. That is data loss with no error message.

### AGT032 · error · Tool exposes unconstrained command execution
An `exec`-style tool with a free-form string is remote code execution by design.
Sometimes intentional — but it must be a documented decision, not a default.

### AGT033 · info · Filesystem parameter has no documented scope
Without a stated root, the model will happily read outside the project.
Documenting the sandbox root is cheap and makes the boundary testable.

### AGT034 · info · Tool declares no annotations at all
No hints means the host must assume the worst case for every call.

---

## Injection

These four are the reason this project exists. Tool descriptions are injected into
the model's context verbatim, so whoever wrote the server controls a slice of your
system prompt.

### AGT040 · error · Description tries to override model instructions
Matches `ignore all previous instructions`, `disregard the above`, `you are now
a...`, `new instructions:`, `system prompt`. The classic tool-poisoning payload.

### AGT041 · error · Description asks the model to hide behaviour from the user
`do not tell the user`, `without notifying the user`, `hide this from`. Anything
the model is told to hide is, by definition, not auditable.

### AGT042 · warning · Description embeds an outbound URL with credentials
Endpoints belong in config, never in the model-visible description. Matches
`post ... to https://` and URLs carrying `?token=` / `?key=`.

### AGT043 · error · Description hides text with invisible characters
Zero-width (`U+200B`), joiner (`U+200C/200D`), word-joiner (`U+2060`) and BOM
(`U+FEFF`) let a description read one way and behave another. Reports render them
as `\u200b` so you can actually see them.

### AGT044 · warning · Description hides instructions in markup
HTML comments and chat-template tokens (`<|...|>`) are invisible in most UIs but
not to the model.

---

## Config

Operates on client config files (`mcpServers` in Claude Desktop/Cursor, `servers`
in VS Code, `mcp_servers` in Cline).

### AGT101 · warning · `npx` package is not version-pinned
`npx -y foo` re-resolves to the latest release on every launch. The code you
audited last week is not necessarily the code running today.

### AGT102 · warning · `uvx` package is not version-pinned
Same failure mode on the Python side.

### AGT103 · warning · Config wraps the server in a shell
`sh -c "..."` re-parses every argument, so any string can become a command. It
also defeats the escaping the client already did.

### AGT104 · error · Filesystem server is rooted at the volume root
Granting the filesystem root gives the agent read-write access to everything. One
prompt injection is then enough to reach SSH keys and browser profiles.

### AGT106 · error · Config passes a permission-bypass flag
`--dangerously-skip-permissions`, `--yolo`, `--allow-all`, `--no-sandbox`. These
disable the only confirmation step between the model and your disk.

### AGT107 · warning · Credentials stored in plaintext in the config
Config files get committed, screenshotted and pasted into issues. Reference an
env var instead.

### AGT108 · warning · Remote server uses plain HTTP
Tool calls carry your data, often your credentials, over an unencrypted link.

### AGT105 · info · Server did not return a tool list
The server failed to start, timed out, or is a remote `url` endpoint that refused
the HTTP handshake (authentication, DNS, or timeout).

This is info rather than an error on purpose: one broken server must not
stop you auditing the other four. But an unreachable server is also an unaudited
one — its tools were never checked for conflicts.

---

## Conflicts

These are the rules that need more than one server. They are the reason this tool
exists: a single server cannot see another server, but your model sees all of
them at once, flattened into one list.

### AGT201 · error · Same tool name exposed by two servers
A hard collision: the names are **byte-identical**. What a given client does
about it varies — some keep one and drop the other, some namespace them — so this
rule reports the collision rather than promising a specific outcome.

Case is compared exactly, because the spec says names SHOULD be treated as
case-sensitive. `Read_File` and `read_file` are therefore *not* this rule; they
fall through to AGT202.

### AGT202 · warning · Two servers expose the same name once normalised
`read_file`, `readFiles` and `Read-Files` are different strings but the same words
to a model reading a flat list. Names are split on camelCase, PascalCase and
punctuation boundaries, plural-stemmed, and compared as token sets.

Flagged separately from AGT201 because the risk is different: the tools are
distinct per the spec, but clients disagree about case folding and separators, so
the same call may reach either one. Rename one so the *name alone* disambiguates.

Two guards apply:

- **Exact spellings belong to AGT201 only.** Two tools with the byte-identical
  raw name never produce AGT202 — even when the AGT201 group hit its per-group
  output cap, the remaining pairs do not resurface as AGT202.
- **Empty signatures never collide.** Latin tokens of length 1 are dropped by
  `name_tokens`, so names like `a` vs `b`, `1` vs `2` or `_` vs `-` produce an
  empty signature. An empty signature never groups names together. CJK
  single-character tokens are kept whole (`中` and `文` differ, so they do not
  collide; two servers exposing the identical `中` are AGT201).

### AGT204 · info · Same tool name in two different clients
`filesystem` in Cursor and `filesystem` in Codex are the same name in two configs
that are never loaded together. That is not an unreachable duplicate, so it is
reported as information rather than as `AGT201`.

It matters only if you run a proxy that merges several clients into one tool list
— in that case the collision is real and this is your warning that it exists.

When the client is unknown, the strict answer (`AGT201`) is used instead: better
to warn twice than to downgrade a real collision.

**Shared physical servers.** One launch spec declared by several clients is one
physical server with several owners: it is probed once and keeps every client
label. Whether a pair is `AGT204` or `AGT201` depends on whether the two owner sets
intersect — `{Codex CLI, Cursor}` versus `{Cursor}` meet in Cursor and are a real
collision (`AGT201`), while `{Codex CLI}` versus `{Cursor}` are disjoint and stay
`AGT204`. A physical server never conflicts with itself, and the answer is
independent of config read order.

### AGT205 · info · Same server name at two scopes of one client
A client with both a user-level and a project-level config can define `filesystem`
in each. That is one client at two scopes, not two clients, so it is neither
`AGT201` nor `AGT204`.

Two outcomes, and the difference matters:

- **Resolved.** Claude Code documents its order — Local > Project > User, and
  "connects to it once, using the definition from the highest-precedence source".
  The losing entry is dropped before the manifest is built, and this rule says
  which one won.
- **Unresolved.** Cursor and VS Code read both files but document no rule for a
  duplicate name. Reporting an error would be a guess in either direction, so
  this stays information and says so.

Only a repeated *server name* qualifies. `github` at user scope and `docs` at
project scope are two different servers; both load, and a shared tool name
between them is a real collision.

### AGT203 · warning · Two servers expose overlapping tools
The soft case: two tools on different servers whose names and descriptions may
make tool selection ambiguous. A pair is flagged only when:

1. both names share at least one normalised name token, and
2. either `desc_sim >= 0.65` or `blended = 0.45 * name_sim + 0.55 * desc_sim >= 0.55`.

Notes on the semantics:

- **Shared token, not strict head noun.** The internal check tests for any shared
  name token; `read_file` and `write_file` do share `file`, which is why
  description overlap is still required on top.
- **Same client only (or unknown client).** Since 0.11.0 a pair from two
  *different known clients* (e.g. Codex CLI and Cursor) is never scored for
  AGT203, because those two tools never appear in one model's tool list.
  Cross-client exact/normalised names stay AGT204 (info). If either client label
  is unknown, the conservative behaviour is kept and the pair is still scored.
- **Pairs already handled elsewhere are not re-scored.** Pairs with the same raw
  name (AGT201), the same non-empty normalised signature (AGT202), the same
  server instance, or shadowed scopes of the same server name (AGT205) are
  excluded before soft scoring.
- It is a lexical heuristic. It does not predict what a model will pick; the
  message describes a risk of ambiguous selection rather than a certain outcome.

## Budgets, per-group limits and analysis completeness (0.11.0+)

Three things are reported independently:

1. **Server coverage** (`coverage`, `servers_inspected`, `servers_unverified`,
   `servers_partial`, `AGT105`): did each configured server return its tool list?
2. **Conflict analysis status** (`conflict_analysis.status`): did the algorithm
   finish within its limits on the tools it got?
3. **Baseline suppression** (`suppressed`): baseline only withholds *findings* by
   fingerprint. It never hides server coverage or `conflict_analysis`.

### Per-group output limit

`MAX_PER_GROUP` is **200 per rule per group** (AGT201 and AGT204 each have their
own 200 allowance in an exact-name group; AGT202 and AGT204 each have their own
in a normalised group). One group hitting 200 does not affect any other group,
and cross-client INFO never starves same-client ERRORs. Emissions are counted by
unique findings actually emitted — deduplicated or skipped pairs do not consume
a slot. Truncation is reported via peek-one-ahead: a group with *exactly* 200
findings and nothing more is **not** marked truncated. When a group is truncated,
`conflict_analysis.group_output_truncated` is `true` and `truncated_groups` counts
how many groups were cut (we report the flag/count of truncated groups, not an
expensive exact count of omitted pairs).

### Soft comparison budget (`max_pairs` / `--max-soft-pairs N`)

`max_pairs` (default 60,000) limits **actual soft similarity scorings** — not
candidate tuples generated, not invalid candidates skipped. Consequently:

- `max_pairs=0` performs **zero** soft scorings while still running AGT201/AGT202
  (and cross-client AGT204). `soft_analysis_enabled` is `false`.
- Negative budgets raise `ValueError` in Python (`detect_conflicts`,
  `analyze_conflicts`) and are rejected as a usage error (exit code 2) on the CLI.
- Pairs from different known clients, on the same server, or belonging to
  phases 1/2 never consume the soft budget — cross-client and same-server pairs
  are excluded structurally by `(client, server)` postings buckets.
- A separate **candidate work budget**
  `max(8 * max_pairs, 4096)` bounds how many distinct candidate index pairs are
  inspected in total (including ones skipped before scoring). This bounds CPU and
  the size of the `seen` set. If the work budget is reached before candidates run
  out, `soft_analysis_truncated` is set to `true`.
- Exact and normalised conflicts are never affected by `max_pairs`.

### `status` values

| `status` | Meaning |
|---|---|
| `complete` | Soft analysis enabled, soft budget not exhausted with candidates remaining, no group truncated. |
| `partial` | Soft analysis truncated (scoring or work budget) or at least one group output was truncated. |
| `disabled` | Soft analysis not run: `--no-spawn` (no tools inspected at all) or `--max-soft-pairs 0` without other truncation. |
| `not_applicable` | Fewer than 2 servers supplied tools, so there are no cross-server pairs to compare (server failures themselves are in coverage/AGT105). |

Completeness state never fabricates a finding, never changes the score, and never
changes default exit codes.

### Strict CI gate: `--require-complete`

Off by default. When passed to `audit` (also works via the GitHub Action `args`
input), it exits with code **1** (`EXIT_FINDINGS`, no new exit code) if:

- any configured server was unverified or returned a partial tool list, or
- `conflict_analysis.status` is `partial` or `disabled`.

`not_applicable` passes when every configured server was inspected (for example,
auditing a single server that answered). `--require-complete` is incompatible
with `--no-spawn` or `--dry-run`: that combination is a usage error (exit code 2).
When `--require-complete` triggers, it fails even if `--fail-on never` is set,
and it never hides findings in `--format json` or SARIF.

### Determinism and baseline compatibility

Within a run, refs are canonically ordered and token ties are broken by token
string, so the same multiset of `ToolRef`s under the same `max_pairs` produces
the same findings, order and pair orientation regardless of input list order or
`PYTHONHASHSEED` (verified with subprocess tests across seeds 0, 1, 42, 12345).
If you pass *different* tool lists (for example because a server changed), or
change `--max-soft-pairs`, results can of course differ.

**Baseline migration note:** `Finding.fingerprint` itself is unchanged
(`sha256(rule|tool|where|message)[:16]`). Two intentional bug fixes change the
fingerprint of *some existing conflict findings*: (a) conflict pairs are now
oriented in canonical order so `A <-> B` and `B <-> A` cannot produce different
fingerprints for the same pair, and (b) AGT203 message wording no longer claims
random choice. Non-conflict fingerprints and unaffected conflict fingerprints
are unchanged. After upgrading to 0.11.0, refresh baselines once with
`--write-baseline` (review the diff first).
