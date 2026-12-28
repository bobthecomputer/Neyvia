# nxCuaModel

Pure helpers for the computer-use preview (plan 15 T16, contract in plans/15-handoff.md "## T16").

- **Public API:** `agentName`, `boxStyle`, `effectLabel`, `elementAt`, `entryText`, `guardLine`, `isYou`, `keyToInput`, `mergeLog`, `pickSession`, `refusalText`, `toCapture`, `wheelToScroll`.
- **Manual:** [computer-use.cl](../../manuals/cl/computer-use.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cua.elementAt`, `cua.keyToInput`, `cua.mergeLog`, `cua.pickSession`, `cua.toCapture`, `cua.wheelToScroll`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxCuaModel.
- **Files:** [web/src/neyvia/next/nxCuaModel.js](../../web/src/neyvia/next/nxCuaModel.js).
