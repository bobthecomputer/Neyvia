# attachments

Files attached to a message: saved on this PC and named in the message for the agent to open.

- **Public API:** `AttachmentError`, `save_files`, `with_files`, `without_files`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `control.attachments-content`, `control.attachments-message`.
- **Dependencies:** [backend.file_links](../backend.file_links/README.md), [backend.proofs_a_control](../backend.proofs_a_control/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/attachments.py](../../src/grant_agent/connected_sessions/attachments.py).
