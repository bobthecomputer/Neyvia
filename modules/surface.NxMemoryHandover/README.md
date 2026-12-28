# NxMemoryHandover

Who said a line and when, in plain words.

- **Public API:** `NxMemoryHandover`, `isProjectLesson`, `memorySaidLine`, `saidOrigin`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `memory.said-handover`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxMemoryHandover.
- **Files:** [web/src/neyvia/next/NxMemoryHandover.jsx](../../web/src/neyvia/next/NxMemoryHandover.jsx).

# nxMemoryHandover

The memory hand-over row (NxMemoryHandover): one quiet line in the thread, the person's words in full colour, who said it and when muted.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxMemoryHandover.css](../../web/src/neyvia/next/nxMemoryHandover.css).
