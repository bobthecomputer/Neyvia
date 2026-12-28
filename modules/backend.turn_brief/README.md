# turn_brief

The turn brief: the host reads the person's message before the model does, and says what a careful reader sees.

- **Public API:** `cheap_model_help`, `delivery_format`, `fixed_lines`, `host_note`, `line_spec`, `practical_guidance`, `questions`, `reading`, `remembered`, `single_line_reply`, `strip`, `translated`, `turn_brief`, `with_turn_brief`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `idea-atlas.harness`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.atlas_brief_spec](../backend.atlas_brief_spec/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.claude_code_mods](../backend.claude_code_mods/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.options_engine.__init__](../backend.options_engine.__init__/README.md), [backend.options_engine.atlas_search](../backend.options_engine.atlas_search/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/turn_brief.py](../../src/grant_agent/turn_brief.py).
