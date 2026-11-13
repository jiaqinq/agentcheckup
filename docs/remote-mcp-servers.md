# Remote MCP servers

Most MCP servers are stdio processes: a `command` and some `args`. A remote
server is a `url`, and agentcheckup treats it differently — there is no process
to start, so it speaks the protocol directly.

## What gets read

For a `url` entry, agentcheckup performs the MCP Streamable HTTP handshake:

1. `POST initialize`
2. `POST notifications/initialized`
3. `POST tools/list`, following `nextCursor` until it runs out

It accepts both response shapes the transport allows: a plain
`application/json` body and a `text/event-stream` body. It echoes the
`Mcp-Session-Id` header the server issues, so paged requests belong to the same
session. One deadline covers the whole exchange, the same way it does for a
stdio server.

The tools it reads are then treated exactly like stdio tools: the same rules,
the same cross-server conflict detection, the same token estimate. They are
counted as *inspected* in the coverage line.

## Configuring a remote server

```json
{
  "mcpServers": {
    "remote": {
      "url": "https://example.com/mcp",
      "headers": {
        "Authorization": "Bearer ..."
      }
    }
  }
}
```

`headers` is optional. Values are never printed: `--dry-run` lists header names
only, and no report includes them.

`type` is read when the config supplies it. `http` and `streamable-http` mean the
current transport; `sse` means the deprecated HTTP+SSE transport, which is not
supported (see below). When `type` is absent, Streamable HTTP is attempted.

## Scanning one endpoint

```bash
agentcheckup scan --url https://example.com/mcp
```

This skips config discovery and lints that one manifest. `--format json` and
`--format sarif` work as they do for a file.

## What is not supported

- **Legacy HTTP+SSE** (`"type": "sse"`). The spec replaced it with Streamable
  HTTP. agentcheckup reports a clear `AGT105` reason instead of guessing at the
  older handshake.
- **Interactive OAuth.** A bearer token in `headers` works. A server that wants
  a browser-based OAuth flow will answer 401 and be reported as unverified.
- **Custom trust stores.** `urllib` uses the system CA bundle. A private CA that
  is not installed there will fail certificate verification.

## Reading a failure

| Reason | What it means |
|---|---|
| `HTTP 401` / `HTTP 403` | The endpoint wants a credential. Add it to `headers`. |
| `could not reach` | DNS or the connection failed. |
| `timed out` | No reply within the deadline. Raise `--timeout` on `audit` if the server is slow. |
| `response was not JSON` | The URL answered, but not with MCP. Check the path. |
| `server returned an error` | The server replied with a JSON-RPC error. |
| `legacy HTTP+SSE` | The config says `type: sse`; use a Streamable HTTP endpoint. |

A server that did not answer is *unverified*, not clean. The coverage line
counts it that way, and its tools are not checked for conflicts.

## Network behaviour

The only outbound requests are to the `url` values in your own config. There is
no telemetry, no upload and no third-party API. `--no-spawn` skips remote
requests along with stdio processes; `--dry-run` prints the URLs without
contacting them.
