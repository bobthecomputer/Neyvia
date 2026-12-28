# nxComposerDrafts

The composer's unsent words and a panel's message on their way out, kept as plain rules so every ordering (an edit before the send, a chat switch, a closed composer, a failed send) can be checked without a browser.

- **Public API:** `appendDraft`, `draftAfterFailure`, `draftAfterSuccess`, `pendingPanelSend`, `putInComposer`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.send.lifecycle-settles`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxComposerDrafts.
- **Files:** [web/src/neyvia/next/nxComposerDrafts.js](../../web/src/neyvia/next/nxComposerDrafts.js).
