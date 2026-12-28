# tool_feelings_contracts

Executable contracts for how the tools felt (tool_feelings.py) and for agent tool noise (the skill generators).

- **Public API:** `check_feelings`, `check_mod_turn_bootstrap`, `check_pack_results`, `check_skill_noise`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `harness-mods.pack.result-reaches-agent`, `harness-mods.skills.no-case-noise`, `tools-depth.feelings.felt-not-proof`, `tools-depth.feelings.mod-turn-bootstrap`, `tools-depth.feelings.reversible-rewrite`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.claude_stream](../backend.connected_sessions.claude_stream/README.md), [backend.model_tool_intelligence](../backend.model_tool_intelligence/README.md), [backend.tool_doors](../backend.tool_doors/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/tool_feelings_contracts.py](../../src/grant_agent/tool_feelings_contracts.py).
