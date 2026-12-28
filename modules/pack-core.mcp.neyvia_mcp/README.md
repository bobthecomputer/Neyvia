# neyvia_mcp

Neyvia's tools for Claude Code: a stdio MCP server that calls the local Neyvia service. Standard library only.

- **Public API:** `Backend`, `Server`, `agent_binding`, `dispatch`, `fit_json`, `installed_backend`, `long_call`, `main`, `mcp_name`, `output`, `result_value`, `text_result`, `unanswered`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cl.answers-in-time`, `harness-mods.pack.result-reaches-agent`, `idea-atlas.mod`, `verify.script.own-service`, `verify.worker.wall`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [plugins/neyvia-core/mcp/neyvia_mcp.py](../../plugins/neyvia-core/mcp/neyvia_mcp.py).
