# change_checks

Checks that run by themselves when a change lands: the fast ones first, the slow ones only where it touched.

- **Public API:** `Recording`, `build_interface_at`, `capture`, `changed_files`, `chat_journey`, `enabled`, `git`, `journey_catalog`, `judge_raw`, `plan`, `remove_export`, `run`, `session_cookies`, `touched_screens`, `visual_check`, `vocabulary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `checks.fast-first`, `checks.journey-guarded`, `checks.syntax`, `checks.visual-frozen-data`, `checks.visual-recheck`, `checks.visual-vocabulary`.
- **Dependencies:** [backend.chromium_review](../backend.chromium_review/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.git_look](../backend.git_look/README.md), [backend.laya_glance](../backend.laya_glance/README.md), [backend.module_map](../backend.module_map/README.md), [backend.neyvia_apply](../backend.neyvia_apply/README.md), [backend.proof_verifier](../backend.proof_verifier/README.md), [backend.rsi_loop](../backend.rsi_loop/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.scene_core.__init__](../backend.scene_core.__init__/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/change_checks.py](../../src/grant_agent/change_checks.py).
