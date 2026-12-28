# nxLive

The live picture of something running hidden on the agent desktop (live_view.py on the service): one long GET that carries NXLF frames, newest only.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxDevFixtures](../surface.nxDevFixtures/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxLive.js](../../web/src/neyvia/next/nxLive.js).
