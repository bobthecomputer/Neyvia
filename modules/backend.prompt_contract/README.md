# prompt_contract

Keep authored instructions intact across SDK tool rounds and session replay.

- **Public API:** `PromptContract`, `PromptContractError`, `SameFailure`, `StuckOnOneCall`, `place_packets`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.main.packet`, `context.native.overflow`, `memory.compaction-fold-ladder`, `memory.correction-security`, `memory.fading-history`, `memory.index-placement`, `transparency.connected-restore`.
- **Dependencies:** [backend.chat_context](../backend.chat_context/README.md), [backend.compaction_policy](../backend.compaction_policy/README.md), [backend.context_window](../backend.context_window/README.md), [backend.fading_history](../backend.fading_history/README.md), [backend.model_capacity](../backend.model_capacity/README.md), [backend.session_compaction](../backend.session_compaction/README.md), [backend.ui_visibility](../backend.ui_visibility/README.md).
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/prompt_contract.py](../../src/grant_agent/prompt_contract.py).
