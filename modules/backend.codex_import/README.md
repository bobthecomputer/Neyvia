# codex_import

Serialize latest publication and pointer reads across threads/processes.

- **Public API:** `CodexAssetImporter`, `load_latest_codex_import_rows`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `a-cli.assets.audit`, `a-cli.assets.config`, `a-cli.assets.import`.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.proofs_a_cli](../backend.proofs_a_cli/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/codex_import.py](../../src/grant_agent/codex_import.py).
