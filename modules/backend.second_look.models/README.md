# models

An isolated, tools-off critic using an existing signed-in CLI. No credential reads.

- **Public API:** `ask`, `critic_mutex`, `disk_ready`, `free_commit_mb`, `guarded_capture`, `object_json`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.cl.provider11](../backend.cl.provider11/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/second_look/models.py](../../src/grant_agent/second_look/models.py).
