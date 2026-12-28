# tool_feelings

How the tools felt: agents say, at the end of a working turn, what was confusing, slow, missing or misleading.

- **Public API:** `active`, `board`, `describes`, `enabled`, `felt`, `folder`, `overlay`, `plain_enough`, `record`, `register_tools`, `rewrite_pass`, `set_asking`, `stop_ask`, `todo`, `tool_name`, `undo`, `validate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `tools-depth.feelings.felt-not-proof`, `tools-depth.feelings.mod-turn-bootstrap`, `tools-depth.feelings.reversible-rewrite`.
- **Dependencies:** [backend.chat_reading](../backend.chat_reading/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.model_tool_intelligence](../backend.model_tool_intelligence/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/tool_feelings.py](../../src/grant_agent/tool_feelings.py).
