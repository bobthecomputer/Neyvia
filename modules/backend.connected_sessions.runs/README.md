# runs

Durable run records for connected sessions, in ``.agent_control/connected_chats.sqlite3``.

- **Public API:** `RunStore`, `agent_exited`, `begins_again`, `is_pending`, `iso`, `mode_kept`, `never_sent`, `only_reads`, `persistent_fields`, `person_stop`, `public_run`, `reconcile_cut_off`, `reports_error`, `request_fingerprint`, `restart_interrupted`, `resume_request_id`, `starts_by_itself`, `unconfirmed`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.broker-same-session`, `capacity.total-budget`, `chat-start.visible-failure`, `chat.sidebar.classify-once`, `codex.host.commands-survive-restart`, `connected.run.agent-gone`, `sessions.run.recovery`, `sessions.run.request`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_work_recovery](../backend.chat_work_recovery/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.kept_databases](../backend.kept_databases/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/connected_sessions/runs.py](../../src/grant_agent/connected_sessions/runs.py).
