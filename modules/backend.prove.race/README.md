# race

race: several fixes tried at once, each in its own copy, with the same check.

- **Public API:** `Fix`, `Raced`, `as_patch`, `edits_of`, `race`, `read_fix`, `take`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.caller_paths](../backend.caller_paths/README.md), [backend.change_history](../backend.change_history/README.md), [backend.prove.behaviour](../backend.prove.behaviour/README.md), [backend.prove.change](../backend.prove.change/README.md), [backend.prove.checks](../backend.prove.checks/README.md), [backend.prove.copies](../backend.prove.copies/README.md), [backend.undo_file_guard](../backend.undo_file_guard/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/prove/race.py](../../src/grant_agent/prove/race.py).
