# nxCommandText

The command a tool call or approval runs, as a person would type it: argv arrays joined, JSON arguments unpacked, and a shell wrapper ("pwsh.exe" -Command '...', bash -lc "...") reduced to the command inside it.

- **Public API:** `commandText`, `isWrapped`, `shortPaths`, `undouble`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxCommandText.
- **Files:** [web/src/neyvia/next/nxCommandText.js](../../web/src/neyvia/next/nxCommandText.js).
