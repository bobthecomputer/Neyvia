# midturn_contracts

Contracts: a question sent mid-turn is answered at the next step, and Codex reasoning shows as Codex wrote it.

- **Public API:** `checks`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `turn-loop.clock-prefixed-message-reaches-model`, `turn-loop.codex-app-encrypted-step-says-so`, `turn-loop.codex-encrypted-step-says-so`, `turn-loop.codex-reasoning-steps-apart-live`, `turn-loop.codex-reasoning-steps-apart-saved`, `turn-loop.midturn-answer-then-work-continues`, `turn-loop.midturn-chat-shows-the-persons-words`, `turn-loop.midturn-intent-rule-answers-first`, `turn-loop.midturn-no-open-step-no-extra-round`, `turn-loop.midturn-question-framed-next-step`, `turn-loop.midturn-resume-once-per-message`, `turn-loop.queued-for-room-not-timed-out-as-silent`, `turn-loop.reasoning-without-item-id-still-one-block`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_stream](../backend.chat_stream/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.codex_items](../backend.connected_sessions.codex_items/README.md), [backend.connected_sessions.neyvia_items](../backend.connected_sessions.neyvia_items/README.md), [backend.continuity_capsule](../backend.continuity_capsule/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_intent_plan](../backend.neyvia_intent_plan/README.md), [backend.sdk_steering](../backend.sdk_steering/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md), [backend.web_backend_chat](../backend.web_backend_chat/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/midturn_contracts.py](../../src/grant_agent/midturn_contracts.py).
