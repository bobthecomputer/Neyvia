# harness_runtime_inspection

Return bounded, secret-free evidence from the selected native harness.

- **Public API:** `inspect_claude_code_router`, `inspect_cli_proxy_api`, `inspect_harness_runtime`, `manage_claude_code_router`, `manage_cli_proxy_api`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.local_caller](../backend.local_caller/README.md), [backend.provider_state_io](../backend.provider_state_io/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/harness_runtime_inspection.py](../../src/grant_agent/harness_runtime_inspection.py).
