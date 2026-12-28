# NxTurnSummary

Where a turn's tokens went: cache reads, fresh input (cache writes included), output, and the cost when the app reported one.

- **Public API:** `NxTurnSummary`, `TurnClock`, `UsageGlance`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxTaskFeedback](../surface.NxTaskFeedback/README.md), [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxFeedbackModel](../surface.nxFeedbackModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxTurnSummary](../surface.NxTurnSummary/README.md).
- **Owner:** Neyvia / NxTurnSummary.
- **Files:** [web/src/neyvia/next/NxTurnSummary.jsx](../../web/src/neyvia/next/NxTurnSummary.jsx).

# nxTurnSummary

Files Neyvia's own folder scan saw change in the turn's last round (turn_loop.py), shell writes included.

- **Public API:** `answerRate`, `checkWords`, `compactTokens`, `costWords`, `metalStats`, `routingLine`, `spokenDuration`, `turnDuration`, `turnSummaries`, `turnUsage`, `usageWords`, `wholeTurnRate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxModelLabel](../surface.nxModelLabel/README.md), [surface.nxSummaryMeaning](../surface.nxSummaryMeaning/README.md), [surface.nxThreadActivityModel](../surface.nxThreadActivityModel/README.md), [surface.nxTransparencyModel](../surface.nxTransparencyModel/README.md), [surface.nxTurnControl](../surface.nxTurnControl/README.md), [surface.nxTurnMessages](../surface.nxTurnMessages/README.md).
- **Owner:** Neyvia / nxTurnSummary.
- **Files:** [web/src/neyvia/next/nxTurnSummary.js](../../web/src/neyvia/next/nxTurnSummary.js).
