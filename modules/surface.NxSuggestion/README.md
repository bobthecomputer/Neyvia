# NxSuggestion

A follow-up task an agent proposed with neyvia.suggest, shown as a card where the call sits in the chat.

- **Public API:** `NxSuggestionCard`, `NxSuggestionCards`, `refreshSuggestion`, `suggestions`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `suggest.card.harness-shapes`, `suggest.card.laya-verdict`, `suggest.owner.lifecycle`.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxGenUi](../surface.NxGenUi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSuggestionModel](../surface.nxSuggestionModel/README.md).
- **Owner:** Neyvia / NxSuggestion.
- **Files:** [web/src/neyvia/next/NxSuggestion.jsx](../../web/src/neyvia/next/NxSuggestion.jsx).

# nxSuggestion

Suggested-task cards in the chat (NxSuggestion.jsx) and the Night Shift queue (NxNightShiftSuggestions.jsx).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.loop.hold-visible`, `suggest.card.laya-verdict`, `suggest.owner.lifecycle`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [web/src/neyvia/next/nxSuggestion.css](../../web/src/neyvia/next/nxSuggestion.css).
