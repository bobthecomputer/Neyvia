# NxSideLine

Engine side / user side (plan 41 L4, backend view_sides.py): every Browser and Preview pane says in one plain line what it shows and who drives it.

- **Public API:** `SideLine`, `SideStated`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxSideLine.
- **Files:** [web/src/neyvia/next/NxSideLine.jsx](../../web/src/neyvia/next/NxSideLine.jsx).

# nxSideLine

Which side a page or app is on and who drives it (plan 41 L4): one quiet line, theme tokens only.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxSideLine.css](../../web/src/neyvia/next/nxSideLine.css).
