# usage_report

Token and plan-usage analytics for the Usage pane (GET /api/ui/usage).

- **Public API:** `aggregate`, `api_equivalent`, `assemble`, `base_model`, `billing_context`, `check_report`, `claude_auth`, `claude_usage_entry`, `codex_auth`, `codex_billing`, `go_refusal`, `go_refusal_active`, `go_refusals`, `go_windows`, `native_billing`, `native_request_rows`, `native_usage_row`, `opencode_auth`, `opencode_billing`, `overview_usage`, `price_for`, `price_request`, `report`, `tool_report`, `neyvia.plan`, `neyvia.usage.read`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [usage.cl](../../manuals/cl/usage.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.claude-session-usage`, `usage.billing.read-sign-in`, `usage.codex.per-response`, `usage.endpoint.shape`, `usage.native.unknown-cache`, `usage.plan.api-equivalent-only`, `usage.price.per-request`.
- **Dependencies:** [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.connected_sessions.plan_limits](../backend.connected_sessions.plan_limits/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.reading_freshness](../backend.reading_freshness/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.usage_scan_cache](../backend.usage_scan_cache/README.md).
- **Owner:** Neyvia / usage.
- **Files:** [src/grant_agent/usage_report.py](../../src/grant_agent/usage_report.py).
