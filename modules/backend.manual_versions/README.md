# manual_versions

Scoped manual revisions: quarantined JSON patches, explicit promotion and lineage.

- **Public API:** `apply_operations`, `binding_sources`, `calling_access`, `latest_scope`, `main`, `manual_call_context`, `pinned_binding`, `pinned_index`, `procedure_limit`, `promote`, `quarantine`, `revision`, `rollback`, `session_manual`, `session_scope`, `step_refusal`, `version_context`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [search-and-ocr.cl](../../manuals/cl/search-and-ocr.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c7.manual-session-continuity`.
- **Dependencies:** [backend.cl.frontier_effects](../backend.cl.frontier_effects/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.manual_state](../backend.manual_state/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.neyvia_workflows](../backend.neyvia_workflows/README.md), [backend.program_tools](../backend.program_tools/README.md), [backend.tool_doors](../backend.tool_doors/README.md), [backend.tool_factory](../backend.tool_factory/README.md).
- **Owner:** Neyvia / search-and-ocr.
- **Files:** [src/grant_agent/manual_versions.py](../../src/grant_agent/manual_versions.py).
