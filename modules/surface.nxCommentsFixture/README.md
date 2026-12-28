# nxCommentsFixture

Development-only stand-in for /api/ui/comments (`?fixtures=1` under `vite dev`; never bundled into a production build: nxComments imports it only behind `import.meta.env.DEV`).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxCommentsFixture.js](../../web/src/neyvia/next/nxCommentsFixture.js).
