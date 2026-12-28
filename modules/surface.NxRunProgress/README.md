# NxRunProgress

Progress points (the run board, the crew panel): every dot is something an agent really did, a step of its own plan or a report it made at that time; a working agent's current step glows at the tip.

- **Public API:** `ProgressMap`, `ProgressTrack`, `TaskProgress`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.run.board`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md).
- **Owner:** Neyvia / NxRunProgress.
- **Files:** [web/src/neyvia/next/NxRunProgress.jsx](../../web/src/neyvia/next/NxRunProgress.jsx).
