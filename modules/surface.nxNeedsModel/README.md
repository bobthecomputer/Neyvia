# nxNeedsModel

Plan 41 R4: the needs line a model writes at the start of its turn (neyvia.needs, src/grant_agent/needs_ladder.py), read back from the tool call so the chat can show it as chips.

- **Public API:** `correctionText`, `isNeedsCall`, `needsOf`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxNeedsModel.
- **Files:** [web/src/neyvia/next/nxNeedsModel.js](../../web/src/neyvia/next/nxNeedsModel.js).
