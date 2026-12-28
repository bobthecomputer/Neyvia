# nxThreadActivityModel

Neyvia's stop gate on a chat row (N4, claude_code_host.send_back_item): it sent the turn back with list items still open, or it gave up at its limit and the turn ended unproven.

- **Public API:** `activityLabel`, `clLabel`, `displayData`, `isPlanTool`, `plainToolName`, `planChange`, `settleToolActivity`, `stopGateLine`, `toolLabel`, `toolSummary`, `vaultLabel`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.excerpt.card-words`, `chat.plan.readable-row`, `chat.stop-gate.sent-back-row`.
- **Dependencies:** [surface.neyviaToolCallPresentation](../surface.neyviaToolCallPresentation/README.md), [surface.nxCommandText](../surface.nxCommandText/README.md), [surface.nxNeedsModel](../surface.nxNeedsModel/README.md), [surface.nxTransparencyModel](../surface.nxTransparencyModel/README.md).
- **Owner:** Neyvia / nxThreadActivityModel.
- **Files:** [web/src/neyvia/next/nxThreadActivityModel.js](../../web/src/neyvia/next/nxThreadActivityModel.js).
