# noise

Periodic noise on the unit tile: every lattice wraps at an integer period, so anything built from these tiles seamlessly, domain warps included (a periodic warp of a periodic field is still periodic).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [rust/texture-forge/src/noise.rs](../../rust/texture-forge/src/noise.rs).
