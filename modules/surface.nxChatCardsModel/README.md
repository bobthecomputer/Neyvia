# nxChatCardsModel

What a chat's panel says about its context and background work, and the marks that read the same numbers: the composer's context mark, plan windows, the sidebar's tidy bar and search scopes.

- **Public API:** `CHAT_SCOPES`, `CONTEXT_PARTS`, `backgroundCard`, `contextApp`, `contextCard`, `contextMeter`, `contextRing`, `limitFillWords`, `percentLabel`, `scopeLabel`, `shortTokens`, `tidyBarWorthwhile`.
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.autopilot.one-item`, `chat.cards.headlines`, `chat.context.window-unknown`, `chat.sidebar.tidy-bar`, `ui.assets.meter-parts`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxChatCardsModel.
- **Files:** [web/src/neyvia/next/nxChatCardsModel.js](../../web/src/neyvia/next/nxChatCardsModel.js).
