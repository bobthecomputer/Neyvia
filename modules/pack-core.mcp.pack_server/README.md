# pack_server

Harness-neutral entrypoint: reviewed Neyvia tools plus session lifecycle aliases.

- **Public API:** `Backend`, `Server`, `adopted`, `claude_session`, `codex_process`, `harness_session`, `lineage`, `main`, `remember`, `session`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `mods.session.no-stray-rows`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [plugins/neyvia-core/mcp/pack_server.py](../../plugins/neyvia-core/mcp/pack_server.py).
