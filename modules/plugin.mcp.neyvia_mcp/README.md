# neyvia_mcp

Claude Code compatibility entrypoint for the shared Neyvia MCP core.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [art-direction.cl](../../manuals/cl/art-direction.cl), [connections.cl](../../manuals/cl/connections.cl), [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [suggest.cl](../../manuals/cl/suggest.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `attention.agent.surfaces`, `conn.chat.tools-reachable`, `design-taste.registered`, `learn.mod-search`, `mod.parity.complete`, `suggest.propose.persisted`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / art-direction.
- **Files:** [plugins/neyvia/mcp/neyvia_mcp.py](../../plugins/neyvia/mcp/neyvia_mcp.py).
