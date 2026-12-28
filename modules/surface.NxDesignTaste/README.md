# NxDesignTaste

Art direction in the chat, where the call sits: the pictures an agent found with neyvia.design.pictures as a strip (thumbnail, credit, licence, Use this), the directions neyvia.design.directions proposed as one card (Propose three more asks

- **Public API:** `NxDesignTasteCards`.
- **Manual:** [art-direction.cl](../../manuals/cl/art-direction.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `design-taste.card.harness-shapes`.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxDesignTasteModel](../surface.nxDesignTasteModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxDesignTaste.
- **Files:** [web/src/neyvia/next/NxDesignTaste.jsx](../../web/src/neyvia/next/NxDesignTaste.jsx).

# nxDesignTaste

Art direction cards in the chat (NxDesignTaste.jsx): the picture strip, the proposed directions and the page check.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxDesignTaste.css](../../web/src/neyvia/next/nxDesignTaste.css).
