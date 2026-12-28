# NxContextMeter

What fills the context window, drawn three ways from one model (nxChatCardsModel.contextMeter): ContextArcs  the composer's 18 px ring: one arc per reported part, a gap between parts, free space as the track, a notch where the app summarise

- **Public API:** `ContextArcs`, `ContextBar`, `SpendBar`, `ringArcs`.
- **Manual:** [design.cl](../../manuals/cl/design.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `ui.assets.meter-parts`.
- **Dependencies:** [surface.nxChatCardsModel](../surface.nxChatCardsModel/README.md).
- **Owner:** Neyvia / NxContextMeter.
- **Files:** [web/src/neyvia/next/NxContextMeter.jsx](../../web/src/neyvia/next/NxContextMeter.jsx).

# nxContextMeter

Context meters (NxContextMeter.jsx).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxContextMeter.css](../../web/src/neyvia/next/nxContextMeter.css).
