# nightshift_ledger

Persisted night periods and every harness attempt, including failed retries.

- **Public API:** `attempt`, `begin`, `finish`, `initialize`, `limits_used`, `make_tables`, `mark_limits`, `observe_model`, `period`, `record`, `recover_claude_usage`, `refuse_while_running`, `rename_run`, `summary`, `timestamp`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.claude-session-usage`, `nightshift.org.colleagues`, `nightshift.org.night-review`.
- **Dependencies:** [backend.connected_sessions.claude_usage](../backend.connected_sessions.claude_usage/README.md), [backend.connected_sessions.live_limits](../backend.connected_sessions.live_limits/README.md), [backend.learning_results](../backend.learning_results/README.md), [backend.mission_timeline](../backend.mission_timeline/README.md), [backend.task_memory_maintenance](../backend.task_memory_maintenance/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/nightshift_ledger.py](../../src/grant_agent/nightshift_ledger.py).
