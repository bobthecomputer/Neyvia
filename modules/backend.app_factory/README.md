# app_factory

Durable local application scaffolding for the Neyvia App Factory.

- **Public API:** `AppFactory`, `job_id_fits`, `main`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `a.factory-draft`, `a.factory-guided-ui`, `a.factory-lineage`, `a.factory-notes-ui`, `a.factory-package`, `a.factory-paths`.
- **Dependencies:** [backend.app_factory_semantics](../backend.app_factory_semantics/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.local_app_install](../backend.local_app_install/README.md), [backend.neyvia_application_contract](../backend.neyvia_application_contract/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.proofs_a_capabilities](../backend.proofs_a_capabilities/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/app_factory.py](../../src/grant_agent/app_factory.py).
