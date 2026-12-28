# nxMemoryCitations

Agents cite a memory by id and revision ("`mem_…`, r1") so Neyvia can tell which memories a turn used (memory_intelligence.finish_turn reads the stored reply).

- **Public API:** `hideMemoryIds`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxMemoryCitations.
- **Files:** [web/src/neyvia/next/nxMemoryCitations.js](../../web/src/neyvia/next/nxMemoryCitations.js).
