# nxNightShiftReads

Night Shift reads shared across the home widget, the board, the morning recap and Settings (15 Oct, T12).

- **Public API:** `MIN_RELOAD_MS`, `READ_CACHE_MS`, `SETTLE_MS`, `forgetReads`, `isNightShiftRead`, `readKey`, `readStats`, `reloadDelay`, `resetReads`, `sharedRead`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.reads.shared`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxNightShiftReads.
- **Files:** [web/src/neyvia/next/nxNightShiftReads.js](../../web/src/neyvia/next/nxNightShiftReads.js).
