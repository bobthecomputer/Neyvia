# proofs_program_calling

Only PTC's executable manual contracts; no global gates or model stand-ins.

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `ptc.anthropic-protocol`, `ptc.chat-card`, `ptc.clean-errors`, `ptc.gateway-and-summary`, `ptc.isolation-and-limits`, `ptc.permissions`, `ptc.route-parity`.
- **Dependencies:** [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.connected_sessions.neyvia_items](../backend.connected_sessions.neyvia_items/README.md), [backend.manual_first](../backend.manual_first/README.md), [backend.neyvia_cl](../backend.neyvia_cl/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.program_anthropic](../backend.program_anthropic/README.md), [backend.program_tools](../backend.program_tools/README.md), [backend.tool_doors](../backend.tool_doors/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_program_calling.py](../../src/grant_agent/proofs_program_calling.py).
