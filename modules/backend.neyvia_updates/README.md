# neyvia_updates

Owner-only source releases; durable detached jobs survive the service swap.

- **Public API:** `changes_status`, `handle_command`, `read_json`, `save`, `serve_preview`, `source_hashes`, `worker`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.update-job-write`.
- **Dependencies:** [backend.caller_paths](../backend.caller_paths/README.md), [backend.durability](../backend.durability/README.md), [backend.git_look](../backend.git_look/README.md), [backend.neyvia_apply](../backend.neyvia_apply/README.md), [backend.neyvia_update_source](../backend.neyvia_update_source/README.md), [backend.neyvia_version](../backend.neyvia_version/README.md), [backend.person_windows](../backend.person_windows/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_updates.py](../../src/grant_agent/neyvia_updates.py).
