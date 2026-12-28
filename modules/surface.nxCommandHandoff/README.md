# nxCommandHandoff

Words voice control's grammar did not know ("connect OpenCode Go"): the launcher reads them as a plain-English command, right where Paul is, and runs a clear reading at once (as dictating into the launcher would).

- **Public API:** `handCommandToLauncher`, `onHandedCommand`, `takeHandedCommand`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxOsStore](../surface.nxOsStore/README.md).
- **Owner:** Neyvia / nxCommandHandoff.
- **Files:** [web/src/neyvia/next/nxCommandHandoff.js](../../web/src/neyvia/next/nxCommandHandoff.js).
