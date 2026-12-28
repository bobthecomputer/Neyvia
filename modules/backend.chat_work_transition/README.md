# chat_work_transition

Recoverable board/plan transition. Lock order: store-wide, then plan board.

- **Public API:** `commit`, `reconcile`, `store_lock`, `validate_save`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/chat_work_transition.py](../../src/grant_agent/chat_work_transition.py).
