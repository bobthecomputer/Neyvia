# config

Shared by the asset crates: one target dir (rust/target, several GB saved on a tight C:) and two jobs, because memory is shared with game chats and Studio.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [rust/texture-forge/.cargo/config.toml](../../rust/texture-forge/.cargo/config.toml).
