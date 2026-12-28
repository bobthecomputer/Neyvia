# tool_fastpath

Answer plain file reads, listings and program calls without starting a shell (night 40, plan idea 26).

- **Public API:** `direct_executable`, `guess_cwd`, `route`, `tokenize`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.native_commands](../backend.native_commands/README.md), [backend.text_encoding](../backend.text_encoding/README.md), [backend.tool_repair](../backend.tool_repair/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/tool_fastpath.py](../../src/grant_agent/tool_fastpath.py).
