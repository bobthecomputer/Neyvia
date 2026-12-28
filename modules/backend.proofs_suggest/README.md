# proofs_suggest

Suggestion contracts checked where the effect happens (neyvia_suggest.propose and Night Shift's feed).

- **Public API:** `check_proposed`, `check_taken`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `suggest.card.harness-shapes`, `suggest.card.laya-verdict`, `suggest.completion.contract-carried`, `suggest.completion.laya-presort`, `suggest.laya.given-bypass`, `suggest.laya.hold-unless-approved`, `suggest.laya.learns-owner-decisions`, `suggest.laya.take-approved`, `suggest.manual.check-observes-stored`, `suggest.nightshift.auto-continues-only`, `suggest.nightshift.intent-in-brief`, `suggest.nightshift.taken`, `suggest.owner.lifecycle`, `suggest.propose.persisted`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_intent_plan](../backend.neyvia_intent_plan/README.md), [backend.nightshift_ledger](../backend.nightshift_ledger/README.md), [backend.proofs_nightshift_loop](../backend.proofs_nightshift_loop/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_suggest.py](../../src/grant_agent/proofs_suggest.py).
