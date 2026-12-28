# proofs_helpers

Executable CL contracts for helpers (neyvia_helpers) and outside-session rows (harness_mod_sessions): a helper starts

- **Public API:** `helper_card_states`, `helper_links_parent`, `helper_starts_inside`, `helper_stop_reaches_current_turn`, `no_stray_rows`, `observations`, `require`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `helpers.card.states`, `helpers.link.parent`, `helpers.start.inside`, `helpers.stop.current-turn`, `mods.session.no-stray-rows`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.connected_sessions.codex_rpc](../backend.connected_sessions.codex_rpc/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.harness_mod_sessions](../backend.harness_mod_sessions/README.md), [backend.neyvia_conversations](../backend.neyvia_conversations/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_helpers.py](../../src/grant_agent/proofs_helpers.py).
