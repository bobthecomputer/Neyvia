# tool_repair

Fast path and quiet repair for model tool calls (night 40, plan ideas 26 and 27).

- **Public API:** `applies_to_shell`, `classify`, `repair`, `run_command`, `unwrap`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `learn.habit-before-run`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_fastpath](../backend.tool_fastpath/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/tool_repair.py](../../src/grant_agent/tool_repair.py).
