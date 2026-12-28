# NxLocalOnly

Local-only (T11) in the interface: a page on the internet is not loaded while it is on, so this screen never reaches out on its own either.

- **Public API:** `LocalOnlyGate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [outputs.cl](../../manuals/cl/outputs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `outputs.rendered-scratch-artifact-journey`.
- **Dependencies:** [surface.NxPaneObserver](../surface.NxPaneObserver/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxSettingsApi](../surface.nxSettingsApi/README.md).
- **Owner:** Neyvia / NxLocalOnly.
- **Files:** [web/src/neyvia/next/NxLocalOnly.jsx](../../web/src/neyvia/next/NxLocalOnly.jsx).
