# model_catalog

Recheck a changed CLI on the next picker read, without launching idle providers.

- **Public API:** `build_model_catalog`, `codex_model_cache_candidates`, `incomplete_listing`, `model_deprecated`, `model_listed`, `newest_of_tier`, `refresh_after_tool_update`, `sign_ins_seen`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-c.models.catalog`.
- **Dependencies:** [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.platform_config](../backend.platform_config/README.md), [backend.proofs_c_models](../backend.proofs_c_models/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/model_catalog.py](../../src/grant_agent/model_catalog.py).
