# NxNightShiftSuggestions

The suggestions Night Shift feeds on (src/grant_agent/neyvia_suggest.py feed): the ones you gave it, the ones an agent marked safe for it to take on its own, and what it already took.

- **Public API:** `NightSuggestions`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.loop.hold-visible`, `suggest.card.laya-verdict`, `suggest.laya.take-approved`, `suggest.nightshift.taken`.
- **Dependencies:** [surface.NxPage](../surface.NxPage/README.md), [surface.NxSuggestion](../surface.NxSuggestion/README.md), [surface.nxNightShiftApi](../surface.nxNightShiftApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxSuggestionModel](../surface.nxSuggestionModel/README.md), [surface.nxWhen](../surface.nxWhen/README.md).
- **Owner:** Neyvia / NxNightShiftSuggestions.
- **Files:** [web/src/neyvia/next/NxNightShiftSuggestions.jsx](../../web/src/neyvia/next/NxNightShiftSuggestions.jsx).
