# model_toolbelt

Per-model toolbelts from measured results (20 Nov, Paul: each model gets the tools and tool order that suit it).

- **Public API:** `belt_env`, `belt_first`, `bounded_advice`, `call`, `family`, `measure`, `model_name`, `picker_lines`, `recommend`, `tool_name`, `turn_line`, `neyvia.toolbelt.check`, `neyvia.toolbelt.recommend`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [toolbelt.cl](../../manuals/cl/toolbelt.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.model_tool_intelligence](../backend.model_tool_intelligence/README.md), [backend.model_toolbelt_contracts](../backend.model_toolbelt_contracts/README.md), [backend.tool_feelings](../backend.tool_feelings/README.md).
- **Owner:** Neyvia / toolbelt.
- **Files:** [src/grant_agent/model_toolbelt.py](../../src/grant_agent/model_toolbelt.py).
