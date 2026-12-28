# chat_checks

Keep agent checks in the existing hidden harness inventory, with direct chat access.

- **Public API:** `check_request`, `classify`, `classify_facts`, `list_sessions`, `protected`, `remember`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.sidebar.classify-once`.
- **Dependencies:** [backend.main_chat](../backend.main_chat/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_checks.py](../../src/grant_agent/chat_checks.py).
