# NxRunDeck

"Who's on it" (pane "runboard", target = a chat's id): everyone working on one chat, the pictures they made, its story and what was read off the screen.

- **Public API:** `LayaChip`, `NxRunDeck`, `RunAssets`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.run.laya`.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxRunBoard](../surface.NxRunBoard/README.md), [surface.NxSidebarParts](../surface.NxSidebarParts/README.md), [surface.NxStory](../surface.NxStory/README.md), [surface.NxWorkAsk](../surface.NxWorkAsk/README.md), [surface.ProviderMark](../surface.ProviderMark/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxRunViewApi](../surface.nxRunViewApi/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSubAgentModel](../surface.nxSubAgentModel/README.md), [surface.nxWhen](../surface.nxWhen/README.md).
- **Owner:** Neyvia / NxRunDeck.
- **Files:** [web/src/neyvia/next/NxRunDeck.jsx](../../web/src/neyvia/next/NxRunDeck.jsx).

# nxRunDeck

Who's on it (NxRunDeck.jsx), the images after a step in the chat, LAYA marks, and the live output pane (NxLivePreview.jsx).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxRunDeck.css](../../web/src/neyvia/next/nxRunDeck.css).
