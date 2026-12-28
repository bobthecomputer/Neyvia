# model_capacity

One reading of "the model is at capacity", shared by every provider path.

- **Public API:** `AnswerBrokeOff`, `CapacityBudgetExhausted`, `TransportRetryExhausted`, `asyncio_cancelled_type`, `attempt_record`, `capacity_budget`, `capacity_wait`, `exception_capacity`, `exception_transport`, `google_quota`, `initial_delay`, `is_capacity`, `minute_limit`, `named_wait`, `plan_limit_wait`, `progress_text`, `provider_error`, `quick_retry`, `retry_kind`, `transport_budget`, `transport_progress_text`, `transport_wait`, `wait_for_cli_capacity`, `wait_seconds`, `wait_until`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.native-cli-bridges`, `capacity.signal`, `capacity.total-budget`, `capacity.transport-budget`, `nightshift.loop.capacity-budget`, `workflow.run.capacity-wait`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.outgoing](../backend.outgoing/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/model_capacity.py](../../src/grant_agent/model_capacity.py).
