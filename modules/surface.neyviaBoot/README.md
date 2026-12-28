# neyviaBoot

The startup splash in index.html covers every loading step (bundle, auth, workspace snapshot, shell chunk, conversation list) as one screen, so the workspace never appears half-empty.

- **Public API:** `neyviaBootMounted`, `neyviaBootReady`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.neyviaReconnect](../surface.neyviaReconnect/README.md).
- **Owner:** Neyvia / neyviaBoot.
- **Files:** [web/src/neyvia/neyviaBoot.js](../../web/src/neyvia/neyviaBoot.js).
