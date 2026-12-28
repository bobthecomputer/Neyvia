# luau_warm

Warm luau-lsp: load Roblox's type definitions once, then type-check a Rojo project's Luau in about a second.

- **Public API:** `LspClient`, `check`, `serve`, `stop`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.local_caller](../backend.local_caller/README.md), [backend.provider_state_io](../backend.provider_state_io/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/luau_warm.py](../../src/grant_agent/luau_warm.py).
