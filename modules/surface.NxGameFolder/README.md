# NxGameFolder

The game tools read one folder on the PC and refuse every path outside it, so the page says which one that is, opens it in Files, and takes what is dropped from there instead of a path typed by hand.

- **Public API:** `GameFolderLine`, `GamePathField`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxDeskApi](../surface.nxDeskApi/README.md), [surface.nxDevicesModel](../surface.nxDevicesModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxGameFolder.
- **Files:** [web/src/neyvia/next/NxGameFolder.jsx](../../web/src/neyvia/next/NxGameFolder.jsx).
