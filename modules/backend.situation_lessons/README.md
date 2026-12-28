# situation_lessons

Lessons from Neyvia's own mistakes, used the next time the same situation comes.

- **Public API:** `approval_waited`, `approval_warning`, `before_brief`, `before_done`, `brief_ended`, `enabled`, `learn`, `lessons`, `line`, `made`, `made_again`, `outcome`, `path_for`, `person_said`, `run_ended`, `signature`, `turn_lines`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `lessons.approval-wait`, `lessons.drop-unhelpful`, `lessons.quiet`, `lessons.remade-file`, `lessons.repeat-brief`, `lessons.unseen-done`.
- **Dependencies:** [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/situation_lessons.py](../../src/grant_agent/situation_lessons.py).
