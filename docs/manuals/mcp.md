# Outbound MCP

## State observers
- `mcp.servers` returns configured transport/auth state, catalog and resource revisions, readiness, and drains the latest 128 incoming notifications per server.
- `mcp.search` discovers every page of a callable server's tool catalog and refreshes it after `notifications/tools/list_changed`.

- Each server row says how it stands (`standing`) and, when it cannot be used, why (`reason`). `mcp.search` names the servers it left out in `notAnswering`.

## Typed actions
- `neyvia.connections.tool_server` with `op: add` proposes a server for the person's own list. They see the exact command or address and decide in Neyvia's window; only then is it saved, and it is there without a restart. Name the keys it needs in `keys`, never their values. Its other ops (`list`, `tools`, `describe`, `call`) use the servers of that list from any chat.
- `mcp.describe` takes `server` and `tool` to return that tool's schema after discovery.
- `mcp.call` takes `server`, `tool`, and `arguments`; mutations additionally require `approved` and can attach an `approvalId` and `missionId`.

## Executable checks
- `mcp.search` with `server` and an empty `query` returns a bounded selection from the complete catalog, without schemas.
- `mcp.servers` exposes incoming resource, progress and readiness notifications rather than discarding them.
- `node scripts/verify-fixwave-mcp.mjs` runs real HTTP sessions on 47962/47963 and a stdio subprocess, asserting pagination, notification refresh, errors, approval gates and session renewal.

## Procedures
- Use `mcp.servers`, then `mcp.search`, then `mcp.describe`, then `mcp.call`; schemas stay deferred until requested.
- A server on this computer needs only `command`, `args` and `env`, as its own instructions give them. Messages are one JSON line each, as MCP defines them. Neyvia turns to the older `Content-Length` format when the server itself writes it; for a server that waits for that format in silence, set `"framing": "content_length"`.
- The person's own list is `.agent_control/mcp_servers.json` in Neyvia's folder (or `mcp_broker.json`, if that exists). It counts in every project and is read again when it changes. A server that is new in it, and was not added through Neyvia, asks the person once before it is started, and again when its command, folder, address or settings change in the file.
- The first start may take 60 seconds, because `npx` and `uvx` download the server then; `startupTimeoutS` changes that.
- Configure a plain `url` or `transport: streamable-http` in the existing broker configuration; optional static `headers` or `http_headers` stay in that configuration, outside model-visible discovery.
- Plain HTTP Codex config rows use the same broker via `CodexPluginAccess.search`, `.describe`, and `.call`; unresolved placeholders, OAuth and app-host transports remain adapter-required.

## Judgement points
- A configured callable transport is not proof of remote authentication; `mcp.call` records the actual call result or auth/approval barrier.
- A catalog that changes repeatedly during discovery fails explicitly; retry `mcp.search` after the server stabilizes.

## Pitfalls
- `mcp.search` returns at most 20 selected tools even though its cached catalog follows all pages.
- `mcp.servers` drains notification history; catalog/resource revisions persist and the queue is bounded.
- `notifications/resources/updated` records a resource revision; fetching a resource still needs its own supported tool.

## Frontier
- Legacy 2024 HTTP+SSE endpoints, OAuth login, sampling and elicitation are unsupported; unsupported HTTP client requests receive a JSON-RPC method-not-supported response.
- SSE reconnects currently do not replay event IDs, so disconnection does not guarantee delivery of every event.
