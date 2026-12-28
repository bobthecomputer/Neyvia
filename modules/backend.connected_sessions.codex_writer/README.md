# codex_writer

Read-only probes of Codex's cross-process writer lock (never touch rollouts).

- **Public API:** `active_writer`, `foreign_writer`, `lock_holders`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `codex.writer.holder-cache`, `proofs-e-host.writer`, `providers.codex.lock`.
- **Dependencies:** [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.mac_open_files](../backend.mac_open_files/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.proofs_a_providers](../backend.proofs_a_providers/README.md), [backend.proofs_e_host](../backend.proofs_e_host/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/codex_writer.py](../../src/grant_agent/connected_sessions/codex_writer.py).
