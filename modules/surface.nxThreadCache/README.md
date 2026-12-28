# nxThreadCache

The last page of each chat this browser showed, kept in IndexedDB so opening it again (after a reload, a desktop restart, or while the PC is busy answering other requests) shows its newest messages at once while the real read catches up.

- **Public API:** `bootPage`, `cacheActive`, `cacheEpoch`, `clearCachedPages`, `dropCachedPage`, `saveCachedPage`, `savedWords`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxMemoryCitations](../surface.nxMemoryCitations/README.md), [surface.nxSummarySignals](../surface.nxSummarySignals/README.md).
- **Owner:** Neyvia / nxThreadCache.
- **Files:** [web/src/neyvia/next/nxThreadCache.js](../../web/src/neyvia/next/nxThreadCache.js).
