# Localhost Automation API

The desktop app has a localhost API for CLI and automation integrations. It is closed until you save an access token (see [Access token](#access-token)): without one, nothing listens on the port.

In the desktop UI, OpenClaw gateway routing is activated for autonomous agent modes (Autopilot / Deep Run / Swarms / Swarm Mega) and disabled outside those modes.

Default bind:

- Host: `127.0.0.1`
- Port: `47635`

## Endpoints

- `GET /health`
  - Returns `{ "ok": true }`
- `GET /v1/state`
  - Returns overlay state snapshot (settings, mode, performance, OpenClaw status, night mode)
- `POST /v1/command`
  - Body is an Agent Control Protocol command object
  - Returns protocol execution response (`ok`, `data`, `error`)

Both `/v1/state` and `/v1/command` always require the saved token:

- `Authorization: Bearer <token>`

A missing or wrong token gets `401`. So does every request to these two while the API is turned off or its token has been removed.

`/health` needs no token, so supervisors can check that the listener is alive. It does not say whether the API is open; `get_localhost_status` does.

Web pages cannot use any of these addresses. A request that carries an `Origin` header, comes from another page (`Sec-Fetch-Site`), or does not name `127.0.0.1` or `localhost` in `Host` gets `403`, even with the right token.

## Approvals

High-risk tools (such as `node.command`) are never run straight away. `action.request` answers with `status: "pending"`, an `approvalId` and a `questionId`, and waits for the person.

The API cannot approve, reject or replace that question: `ui.answer` or `ui.ask` with its `questionId` gets `403`. Only Neyvia's own window can answer it, with these Tauri invoke commands:

- `list_pending_approvals` returns each waiting request with its `toolId` and `args`
- `resolve_action_approval` with payload `{ payload: { approvalId: string, approved: boolean } }`

The interface does not list these requests yet, so for now they stay pending.

`ui.answer` still works for ordinary questions, such as the ones asked with `ui.ask`.

## Example command call

```bash
curl -X POST "http://127.0.0.1:47635/v1/command" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{"command":"overlay.open"}'
```

## Access token

The token is managed with Tauri invoke commands from Neyvia's own window. The interface has no setting for it yet.

- `save_localhost_api_token_command` with payload `token: string` (at least 16 characters) saves the token and opens the API
- `clear_localhost_api_token_command` removes it; from then on `/v1/state` and `/v1/command` refuse every request, and after a restart nothing listens
- `has_localhost_api_token_command`
- `configure_localhost_api` with payload `{ payload: { enabled: boolean, port?: number } }` turns the API on or off. While the API is running, a new port is used after a restart
- `get_localhost_status` returns `enabled`, `port`, `running` (something listens on the port) and `lastError` (why the API is closed or could not start although it is turned on)

Give the token only to programs you trust: whoever has it can read the clipboard and the title of the active window without asking you.

## OpenClaw gateway management (Tauri invoke commands)

- `get_openclaw_status`
- `connect_openclaw_gateway` with optional payload `{ payload: { gatewayUrl?: string } }`
- `disconnect_openclaw_gateway`
- `save_openclaw_gateway_token` with payload `token: string`
- `clear_openclaw_gateway_token`
- `has_openclaw_gateway_token`
- `send_openclaw_message` with payload `{ message: string }`

`get_openclaw_status` includes connection telemetry such as `connected`, `lastError`, `reconnectAttempt`, `queuedOutbound` (messages waiting for replay), and `pendingAckCount`.

## Desktop autonomous dashboard commands (Tauri invoke)

- `get_autonomy_dashboard_snapshot` with payload `{ payload?: { root?: string } }`
- `run_agent_vibe_status_command` with payload `{ payload?: { root?: string } }`
- `run_agent_vibe_continue_command` with payload `{ payload: { root?: string, cycles?: number, iterations?: number, mode?: string, profile?: string, mergePolicy?: string } }`
- `run_agent_soak_command` with payload `{ payload: { root?: string, objective: string, docs?: string[], cycles?: number, iterations?: number, mode?: string, profile?: string, mergePolicy?: string } }`

Desktop task-model routing lets users define provider/model preferences per task class (frontend/backend/verification/research/general); those preferences are forwarded to OpenClaw in prompt metadata.

## Provider secret management (keychain-backed)

These commands keep a key in the OS keychain. Neyvia's own Connections page does not use them: the keys saved there are kept unencrypted in Neyvia's data folder (`.agent_control/provider_secrets.json`).

- `save_provider_secret_command` with payload `{ provider_id: string, secret: string }`
- `clear_provider_secret_command` with payload `{ provider_id: string }`
- `has_provider_secret_command` with payload `{ provider_id: string }`
- `get_provider_secret_presence_command` with payload `{ provider_ids: string[] }`

## Security notes

- The server binds to loopback only.
- The API stays closed until an access token is saved, and checks that token on every request except `/health`.
- Requests from web pages are refused, including pages whose name was pointed at this computer (DNS rebinding).
- High-risk actions need the person's approval in Neyvia's own window. The API that asked cannot approve.
- Node command execution requires exact command allowlist matches.
- The OpenClaw gateway token, and provider secrets saved with the commands above, are stored in the OS keychain. Keys saved in Connections are not: they are in a file in Neyvia's data folder, unencrypted. On a Mac or Linux only your own account can read it; on Windows it has the permissions of that folder.
