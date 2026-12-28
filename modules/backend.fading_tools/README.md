# fading_tools

Native tools over fading memory: a per-scope ledger for missions and Night Shift, and chat-history recall.

- **Public API:** `ProjectHistory`, `handlers`, `tool_specs`, `wake_packet_text`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [transparency.cl](../../manuals/cl/transparency.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `efficiency.manual.fading-history-observes-goal`, `memory.fading-history-recovery`, `memory.fading-ledger`, `transparency.connected-recall`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.connected_recall](../backend.connected_recall/README.md), [backend.fading_history](../backend.fading_history/README.md), [backend.fading_memory](../backend.fading_memory/README.md), [backend.main_chat](../backend.main_chat/README.md), [backend.native_spawn_contracts](../backend.native_spawn_contracts/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/fading_tools.py](../../src/grant_agent/fading_tools.py).
