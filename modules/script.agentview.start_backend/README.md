# start_backend

Isolated agent-view proof backend on 48901, started with a hidden console so that console children (codex app-server, dictation engine) inherit it and never show a window.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/agentview/start_backend.ps1](../../scripts/agentview/start_backend.ps1).
