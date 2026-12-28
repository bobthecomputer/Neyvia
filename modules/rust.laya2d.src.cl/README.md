# cl

The CL side: game-art predicates read from manuals/cl/laya-2d.cl (`-- @predicate {json}` lines), judged with the same bounded three-valued language as scene_core.evaluate.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [rust/laya2d/src/cl.rs](../../rust/laya2d/src/cl.rs).
