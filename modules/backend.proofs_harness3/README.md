# proofs_harness3

Self-check for the harness work of wave 42 (ideas 25-27, 32-33, 35, 43, 47 and the gateway fast path).

- **Public API:** `attempts_off_by_default`, `attempts_pick_best`, `fix_from_chat`, `gateway_fast_path`, `help_compact`, `learned_in_manual`, `quiet_repair`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `harness.attempts-off-by-default`, `harness.attempts-pick-best`, `harness.fix-from-chat`, `harness.gateway-fast-path`, `harness.help-compact`, `harness.learned-in-manual`, `harness.quiet-repair`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.attempts](../backend.attempts/README.md), [backend.cl.integration](../backend.cl.integration/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.neyvia_cl](../backend.neyvia_cl/README.md), [backend.neyvia_intent_plan](../backend.neyvia_intent_plan/README.md), [backend.paul_manual](../backend.paul_manual/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_harness3.py](../../src/grant_agent/proofs_harness3.py).
