# undo_file_guard

Undo writes bound to the same file and folders for the entire compare/write interval.

- **Public API:** `FileGuardError`, `make_folder`, `remove_folder`, `replace_checked`, `supported`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track.undo-write-races`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/undo_file_guard.py](../../src/grant_agent/undo_file_guard.py).
