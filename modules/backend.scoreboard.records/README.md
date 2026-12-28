# records

Conservative replay of the chat and usage records Neyvia already keeps.

- **Public API:** `RecordedFeedback`, `RecordedRuns`, `ledger_rows`, `measure`, `readonly`, `receipt_cost`, `run_minutes`, `sessions`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.learn_after_run](../backend.learn_after_run/README.md), [backend.memory_capture](../backend.memory_capture/README.md), [backend.model_usage](../backend.model_usage/README.md), [backend.project_brief](../backend.project_brief/README.md), [backend.scoreboard.__init__](../backend.scoreboard.__init__/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_feedback](../backend.task_feedback/README.md), [backend.usage_report](../backend.usage_report/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/scoreboard/records.py](../../src/grant_agent/scoreboard/records.py).
