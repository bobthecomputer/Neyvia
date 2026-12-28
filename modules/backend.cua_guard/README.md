# cua_guard

Fail-closed input-desktop observation for isolated computer-use sessions.

- **Public API:** `ZeroDisturbanceGuard`, `refusal`, `waits_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `computer-use.guard.window-observation-bound`, `computer-use.manual.checks-observe-goal`.
- **Dependencies:** [backend.owner_input_tag](../backend.owner_input_tag/README.md), [backend.person_windows](../backend.person_windows/README.md), [backend.process_tree](../backend.process_tree/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/cua_guard.py](../../src/grant_agent/cua_guard.py).
