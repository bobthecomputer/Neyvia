# codex_host

A Codex app-server that outlives the Neyvia service.

- **Public API:** `CodexHost`, `HostedServer`, `MessageTooLong`, `ProxyProcess`, `base_dir`, `enabled`, `lines_or_stop`, `retire_orphans`, `servers_at_work`, `signin_identity`, `whole_lines`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `codex.host.commands-survive-restart`.
- **Dependencies:** [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/connected_sessions/codex_host.py](../../src/grant_agent/connected_sessions/codex_host.py).
