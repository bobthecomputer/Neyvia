# nxChatPresentation

The human-facing projection of legacy and current host-decorated chat data.

- **Public API:** `chatTitle`, `continuationItems`, `orderLiveItem`, `presentSession`, `providerError`, `visibleUserText`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.continuation.quiet-reasons`, `chat.host-packet-titles`, `chat.live-saved-order`, `home.new-chat-visible`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxChatPresentation.
- **Files:** [web/src/neyvia/next/nxChatPresentation.js](../../web/src/neyvia/next/nxChatPresentation.js).
