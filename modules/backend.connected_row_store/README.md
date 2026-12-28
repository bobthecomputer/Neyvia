# connected_row_store

What the chat list is made from, kept across restarts: the facts of every Claude transcript, and listed chats' rows.

- **Public API:** `keep_transcript_facts`, `load`, `save`, `transcript_facts`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_row_store.py](../../src/grant_agent/connected_row_store.py).
