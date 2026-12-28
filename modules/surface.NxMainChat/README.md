# NxMainChat

The main chat (src/grant_agent/main_chat.py): one chat that never ends.

- **Public API:** `MainChatDays`, `MainChatFirst`, `MainChatKnows`, `MainChatRow`, `chatsFromFeed`, `useMainChat`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.main.lesson`, `chat.main.start`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxSidebarParts](../surface.NxSidebarParts/README.md), [surface.NxTodayCard](../surface.NxTodayCard/README.md), [surface.ProviderMark](../surface.ProviderMark/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxMainChatModel](../surface.nxMainChatModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSummaryCadence](../surface.nxSummaryCadence/README.md).
- **Owner:** Neyvia / NxMainChat.
- **Files:** [web/src/neyvia/next/NxMainChat.jsx](../../web/src/neyvia/next/NxMainChat.jsx).

# nxMainChat

The main chat (NxMainChat.jsx): the sidebar's first row and the "What it knows" card in its side panel.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxMainChat.css](../../web/src/neyvia/next/nxMainChat.css).
