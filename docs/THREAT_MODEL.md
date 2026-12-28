# Threat Model (Desktop Overlay)

## Scope

This model covers the local Tauri desktop runtime, localhost automation API, OpenClaw gateway link, and tool execution path.

## Assets

- User prompts and transcripts
- Context payloads (clipboard, active window metadata, optional screenshot reference)
- Approval decisions and audit logs
- OpenClaw gateway credentials

## Trust boundaries

- UI <-> backend command boundary
- localhost clients <-> backend boundary
- backend <-> OpenClaw local gateway boundary
- backend <-> external command execution boundary

All tools/skills/plugins are treated as untrusted by default.

## Main risks and mitigations

1. **Untrusted tool execution**
   - Mitigation: per-mode allowlists and explicit tool gating
   - Mitigation: high-risk tools require explicit approval
   - Mitigation: node command execution uses exact allowlist matches (no wildcards)

2. **Destructive actions without consent**
   - Mitigation: destructive tool IDs route to pending approval records
   - Mitigation: question bubbles capture user decision before execution
   - Mitigation: the localhost API that asks for an action cannot answer its approval; only Neyvia's own window can

3. **Credential leakage**
   - Mitigation: OpenClaw token stored in OS keychain via `keyring` (encrypted at rest)
   - Mitigation: provider keys saved in Connections are kept in Neyvia's data folder on this computer and are never shown again. They are not encrypted there: see Residual risk

4. **Silent/opaque agent activity**
   - Mitigation: append-only JSONL audit log for key actions and decisions
   - Mitigation: structured events emitted for UI visibility
   - Mitigation: OpenClaw reconnect/error/rejection events are audited for post-incident analysis
   - Mitigation: OpenClaw ack telemetry tracks pending/unacked outbound messages

5. **Over-capture of user context**
   - Mitigation: context capture is trigger-based only (never continuous)
   - Mitigation: screenshot capture remains explicit and gated

## Residual risk

- Provider keys saved in Connections are kept as readable text in Neyvia's data folder (`.agent_control/provider_secrets.json`). On a Mac or Linux the file is readable by your own account only; on Windows it has the permissions of the folder it is in. Any program or agent that runs under your account can read it.
- Words typed in the file editor and not saved yet are kept as readable text in Neyvia's data folder (`.agent_control/file_drafts`), so that a crash or an update does not lose them. Only the person's own window can read them through Neyvia, and on a Mac or Linux only your own account can open the files. They are deleted when the file is saved, when you throw the words away, and three months after the last change. Files that can hold keys or passwords (such as `.env`) are never copied there. As with the keys above, a program that runs under your account can read them.
- The localhost API is closed until an access token is saved. Any program that then gets hold of the token can use the API, including reading the clipboard, but it cannot approve a high-risk action.
- Allowlisted external commands may still run harmful subcommands if the allowlist is too broad.
- OpenClaw replay protection now includes event-id dedupe, nonce/integrity envelope fields, and ack-tracked outbound replay.

## Recommended hardening next

- Rotate localhost API token periodically and scope token distribution.
- Add stricter per-tool arg validation and command timeout/output quotas.
- Upgrade integrity checksum to shared-secret/HMAC verification between desktop and gateway.
- Add encrypted transcript-at-rest option.
