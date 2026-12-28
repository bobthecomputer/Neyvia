# fix_from_chat

A bug fixed in a chat becomes a contract that fails on the old code (plan 41, idea 43, automatic).

- **Public API:** `after_turn`, `check_all`, `diff_text`, `enabled`, `head_of`, `looks_like_bug`, `main`, `make`, `new_tree`, `old_tree`, `run_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `harness.fix-from-chat`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.git_look](../backend.git_look/README.md), [backend.learned_rules](../backend.learned_rules/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.project_brief](../backend.project_brief/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/fix_from_chat.py](../../src/grant_agent/fix_from_chat.py).
