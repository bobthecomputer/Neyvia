# NxPage

The one way a screen is put together, so every screen reads the same: the title bar (NxStage) names it, then one tool line, then sections of rows on a single left edge.

- **Public API:** `Empty`, `Find`, `Fold`, `Menu`, `Page`, `Row`, `Section`, `useRowMenu`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxPage.
- **Files:** [web/src/neyvia/next/NxPage.jsx](../../web/src/neyvia/next/NxPage.jsx).

# nxPage

How every screen is laid out (NxPage.jsx): one left edge, one row, one heading, one gap.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxPage.css](../../web/src/neyvia/next/nxPage.css).
