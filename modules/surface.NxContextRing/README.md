# NxContextRing

Where the window size came from, in plain words (compaction_policy.py and the app adapters name it).

- **Public API:** `ContextRing`, `ContextSetting`, `windowSourceWords`.
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `ui.assets.meter-parts`.
- **Dependencies:** [surface.NxContextMeter](../surface.NxContextMeter/README.md), [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxRunChip](../surface.NxRunChip/README.md), [surface.nxChatCardsModel](../surface.nxChatCardsModel/README.md), [surface.nxContextUsage](../surface.nxContextUsage/README.md), [surface.nxTurnSummary](../surface.NxTurnSummary/README.md).
- **Owner:** Neyvia / NxContextRing.
- **Files:** [web/src/neyvia/next/NxContextRing.jsx](../../web/src/neyvia/next/NxContextRing.jsx).

# nxContextRing

Styles nxContextRing with Neyvia's shared theme tokens.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxContextRing.css](../../web/src/neyvia/next/nxContextRing.css).
