# neyvia_suggest

Suggestions: concrete follow-up tasks an agent proposes, kept for the person and for Night Shift.

- **Public API:** `backfill`, `call`, `chat_asks`, `completion`, `completion_text`, `dismiss`, `edit`, `feed`, `get`, `give`, `intent_notes`, `laya_observation`, `laya_verdict`, `learn_soon`, `night_is_live`, `owner_intent`, `policy`, `propose`, `queue`, `request`, `restore`, `set_policy`, `settle`, `started`, `store_path`, `suggestions`, `task_args`, `task_id`, `teach`, `ungive`, `neyvia.suggest`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `suggest.card.harness-shapes`, `suggest.completion.contract-carried`, `suggest.laya.given-bypass`, `suggest.laya.hold-unless-approved`, `suggest.laya.learns-owner-decisions`, `suggest.laya.take-approved`, `suggest.manual.check-observes-stored`, `suggest.nightshift.auto-continues-only`, `suggest.nightshift.intent-in-brief`, `suggest.nightshift.taken`, `suggest.owner.lifecycle`, `suggest.propose.persisted`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.goals](../backend.cl.goals/README.md), [backend.claude_code_mods](../backend.claude_code_mods/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.laya_host](../backend.laya_host/README.md), [backend.laya_instant](../backend.laya_instant/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_contracts](../backend.nightshift_contracts/README.md), [backend.nightshift_ledger](../backend.nightshift_ledger/README.md), [backend.proofs_suggest](../backend.proofs_suggest/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / suggest.
- **Files:** [src/grant_agent/neyvia_suggest.py](../../src/grant_agent/neyvia_suggest.py).
