# NxChatCards

Details, the panel's one tab that is always there: the facts about this chat in one list (which model, where, how full, how much of the plan is left), then what is rarely wanted, folded.

- **Public API:** `NxChatCards`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.cards.context-facts`, `chat.cards.headlines`, `chat.cards.optional-active`, `chat.context.measured-compaction`.
- **Dependencies:** [surface.NxAutopilot](../surface.NxAutopilot/README.md), [surface.NxChatCard](../surface.NxChatCard/README.md), [surface.NxContextMeter](../surface.NxContextMeter/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxMainChat](../surface.NxMainChat/README.md), [surface.NxMemoryPanel](../surface.NxMemoryPanel/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPlayPanel](../surface.NxPlayPanel/README.md), [surface.NxReading](../surface.NxReading/README.md), [surface.NxRuntime](../surface.NxRuntime/README.md), [surface.NxSidebarParts](../surface.NxSidebarParts/README.md), [surface.NxWorkStatus](../surface.NxWorkStatus/README.md), [surface.NxWorkflow](../surface.NxWorkflow/README.md), [surface.NxWorkspacePanel](../surface.NxWorkspacePanel/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxChatCardsApi](../surface.nxChatCardsApi/README.md), [surface.nxChatCardsModel](../surface.nxChatCardsModel/README.md), [surface.nxChatNames](../surface.nxChatNames/README.md), [surface.nxDashboardModel](../surface.nxDashboardModel/README.md), [surface.nxDevicesModel](../surface.nxDevicesModel/README.md), [surface.nxFolderWords](../surface.nxFolderWords/README.md), [surface.nxLiveWorkModel](../surface.nxLiveWorkModel/README.md), [surface.nxNewChatFolders](../surface.nxNewChatFolders/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxReadingModel](../surface.nxReadingModel/README.md), [surface.nxStore](../surface.nxStore/README.md), [surface.nxSwitchedOnApi](../surface.nxSwitchedOnApi/README.md), [surface.nxSwitchedOnModel](../surface.nxSwitchedOnModel/README.md), [surface.nxWorkspaceHooks](../surface.nxWorkspaceHooks/README.md).
- **Owner:** Neyvia / NxChatCards.
- **Files:** [web/src/neyvia/next/NxChatCards.jsx](../../web/src/neyvia/next/NxChatCards.jsx).

# nxChatCards

The chat's side cards (NxChatCards, 15 Oct): a stack of compact cards, each one header line (icon, title, value, chevron) that opens on click, after the Claude Code desktop app.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxChatCards.css](../../web/src/neyvia/next/nxChatCards.css).
