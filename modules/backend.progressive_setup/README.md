# progressive_setup

Plain-language, resumable first-run contract for Neyvia.

- **Public API:** `build_progressive_setup`, `load_first_run_state`, `update_first_run_state`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `a-cli.setup.state`, `a-cli.setup.view`.
- **Dependencies:** [backend.cli_catalog](../backend.cli_catalog/README.md), [backend.connected_chrome](../backend.connected_chrome/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.proofs_a_cli](../backend.proofs_a_cli/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/progressive_setup.py](../../src/grant_agent/progressive_setup.py).
