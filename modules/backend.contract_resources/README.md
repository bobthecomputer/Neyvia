# contract_resources

Cross-process resource guards for bounded contract workers.

- **Public API:** `MemoryWatch`, `capture_resource_bounded`, `heavy_slot`, `memory_limit_exceeded`, `memory_watch`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.measured-coverage`, `p22.trace-resource-boundaries`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.resource_admission](../backend.resource_admission/README.md), [backend.runs_root](../backend.runs_root/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/contract_resources.py](../../src/grant_agent/contract_resources.py).
