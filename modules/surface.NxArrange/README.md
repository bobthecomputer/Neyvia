# NxArrange

Everything movable (07 §2, Paul's HyperOS reference): each side region of the shell sits in a <Region> with a splitter on the edge that faces the conversation, and Arrange mode adds a bar to reorder regions, choose the chat's dock side and

- **Public API:** `ArrangeBar`, `Region`, `Splitter`, `WIDTH_VARS`, `useViewportWidth`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxLayoutModel](../surface.nxLayoutModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPanelModel](../surface.nxPanelModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxArrange.
- **Files:** [web/src/neyvia/next/NxArrange.jsx](../../web/src/neyvia/next/NxArrange.jsx).

# nxArrange

The movable layout (NxArrange): regions, splitters, Arrange mode, scenes.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxArrange.css](../../web/src/neyvia/next/nxArrange.css).
