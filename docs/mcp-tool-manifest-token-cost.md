# What an MCP tool manifest costs in tokens

`agentcheckup` estimates the size of the tool definitions it could read, including
names, descriptions and parameter schemas. Clients may cache, transform or select
tools. The estimate is useful for comparing configurations, not predicting a bill.

## Check the two bundled mock servers (0.12.0)

From the repository root with this source checkout installed, run the following
example. `--no-discover` keeps local client configurations out of the audit.
The command starts only the two sample processes in the specified fixture.

```console
$ agentcheckup audit --no-discover --config tests/fixtures/ci_config.json --token-breakdown --max-manifest-tokens 450 --fail-on never
agentcheckup 0.12.0  |  2 server(s)  |  4 tool(s)  |  ~442 manifest tokens
...
manifest budget: within_budget (limit 450 tokens)
manifest tokens by server (estimated from observed tools):
    'files': ~228 tokens, 2 tool(s) [complete]
    'git': ~215 tokens, 2 tool(s) [complete]
    Each estimate is rounded separately. The total uses one combined list.
```

The total combines the tools of all deduplicated server instances selected for
this audit. Different clients may see different subsets. Each row is estimated
as a separate JSON list, so delimiters and rounding can make the sum differ by
a few tokens. The budget always uses the combined list.

## Reading the breakdown

`--token-breakdown` uses the same tool lists as the conflict checks. It never
adds probes. Rows are sorted by decreasing estimated tokens, then server key.
Text shows up to ten rows. Use `--verbose` to show all. JSON `token_breakdown`
and SARIF `runs[0].properties.tokenBreakdown` contain all rows.

| Status | Meaning | Tool count and estimate |
| --- | --- | --- |
| `complete` | The server returned a full list | Zero for a verified empty list |
| `partial` | Listing stopped early | Only observed definitions count |
| `unverified` | Listing failed or was skipped | Both values are `null` |

With `--no-spawn`, all rows are unverified. The numerical `estimated_tokens`
field counts observed definitions only. A zero by itself cannot establish
that all servers were inspected.

## Set a CI limit

`--max-manifest-tokens N` accepts a non-negative integer. JSON `manifest_budget`
and SARIF `runs[0].properties.manifestBudget` contain `limit`, `estimated_tokens`
and `status`. With all lists available, an estimate at or below N is
`within_budget`. A larger estimate is `exceeded`. An invalid configuration,
unverified server or partial list takes precedence and yields `incomplete`.

Both `exceeded` and `incomplete` produce exit 1, even with a baseline or
`--fail-on never`. The example uses the latter to ignore the deliberately
duplicated tool name when choosing the exit code. Change 450 to 441 to trigger
a budget failure. The budget does not change the score or add findings.

An invalid limit or combining a limit with `--dry-run` or `--no-spawn` produces
exit 2 before any probes. Limiting soft conflict comparisons does not discard
definitions. Use `--require-complete` as well to require full conflict analysis.

## How the estimate is produced

No tokenizer dependency. `tiktoken` ships per-platform native wheels and downloads
model data on first use, which is a bad trade for a CLI that has to run in CI on
arbitrary machines.

```
CJK characters         1 token each
everything else        max(1, round(characters / 4))
```

The `max(1, ...)` keeps a string of one or two non-CJK characters from rounding to
zero. The manifest is serialised as compact JSON and the rule is applied to the
result. An empty list contributes zero tokens.

Different model tokenizers give different counts for the same text. Compare
changes using the same client scope and the same estimation method.

## Where the cost comes from

In practice the descriptions dominate, not the names. A schema with ten parameters
each carrying a paragraph of `description` costs several times what the same schema
costs with one-line descriptions.

If a server is expensive and you cannot remove it, the cheap fix is usually to
shorten parameter descriptions rather than to drop tools — but that is a judgement
call, and `agentcheckup` only reports the number.

## Related rules

`AGT011` (description too short) and `AGT014` (return shape not stated) push in the
opposite direction from cost: they ask for *more* description, because an
undescribed parameter makes the model guess. Both are `info`, and the scoring caps
how much `info` findings can cost, so a verbose manifest is not penalised for being
verbose.

## See also

- [Conflict detection](mcp-tool-conflict-detection.md)
- [Configuration auditing](mcp-configuration-auditing.md)
- [Repository](https://github.com/jiaqinq/agentcheckup) · [PyPI](https://pypi.org/project/agentcheckup/)
