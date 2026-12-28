# laya_vision

Evolving vision (plan 24): the model look, look memory, and lens authoring.

- **Public API:** `BudgetExhausted`, `LookLog`, `answer_consistent`, `author_lens`, `author_schema`, `kebab`, `look`, `look_cl`, `look_schema`, `question_for`, `recall`, `remember`, `scene_digest`.
- **Manual:** [laya-glance.cl](../../manuals/cl/laya-glance.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `laya.look.prompt-fidelity`.
- **Dependencies:** [backend.autopilot_model](../backend.autopilot_model/README.md), [backend.laya_glance](../backend.laya_glance/README.md), [backend.laya_instant](../backend.laya_instant/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.scene_core.lenses](../backend.scene_core.lenses/README.md).
- **Owner:** Neyvia / laya-glance.
- **Files:** [src/grant_agent/laya_vision.py](../../src/grant_agent/laya_vision.py).
