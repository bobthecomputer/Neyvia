# memory_scope

Canonical repo cue scope, with a one-time import from the owning host's old store.

- **Public API:** `earlier_store`, `follow_moved_data`, `import_legacy`, `place_of`, `repository_scope`, `settle_data_folder`, `store_path`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.service_handover](../backend.service_handover/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/memory_scope.py](../../src/grant_agent/memory_scope.py).
