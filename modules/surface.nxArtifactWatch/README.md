# nxArtifactWatch

Changes to open artifacts, pushed by the PC (GET /api/ui/panes/artifacts, src/grant_agent/neyvia_panes.py stream_artifacts).

- **Public API:** `useArtifactPush`, `watchArtifact`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `pane.artifact.push`.
- **Dependencies:** [surface.nxPanesApi](../surface.nxPanesApi/README.md).
- **Owner:** Neyvia / nxArtifactWatch.
- **Files:** [web/src/neyvia/next/nxArtifactWatch.js](../../web/src/neyvia/next/nxArtifactWatch.js).
