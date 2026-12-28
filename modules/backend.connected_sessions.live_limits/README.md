# live_limits

Read quotas through the installed CLIs. No credential files or raw terminal receipts.

- **Public API:** `LimitsUnavailable`, `LiveLimits`, `NoPlanWindows`, `NotAsked`, `NotInstalled`, `SignedOut`, `existing_service`, `parse_claude_usage`, `read_claude`, `read_claude_preferring_mod`, `read_codex`, `read_opencode`, `scratch_fixture`, `service_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.org.plan-reset-resume`, `p22.chat-history-sidebar-journey`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_claude_chats](../backend.connected_claude_chats/README.md), [backend.connected_sessions.claude_terminal](../backend.connected_sessions.claude_terminal/README.md), [backend.connected_sessions.claude_trust](../backend.connected_sessions.claude_trust/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.connected_sessions.plan_limits](../backend.connected_sessions.plan_limits/README.md), [backend.reading_freshness](../backend.reading_freshness/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/connected_sessions/live_limits.py](../../src/grant_agent/connected_sessions/live_limits.py).
