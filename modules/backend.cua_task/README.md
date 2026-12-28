# cua_task

LAYA desktop adapter over the existing isolated, owner-granted CUA service.

- **Public API:** `DesktopTask`, `fingerprint`, `irreversible`, `may_repeat`, `receipt`, `run`, `scene`, `selector`, `task_for`, `unique_selector`, `validate`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cua.drive.agent-watch`, `cua.drive.fresh-action`, `cua.drive.owner-wall`, `cua.drive.postcheck`, `cua.drive.rollback`, `cua.drive.semantic-state`, `cua.drive.state-race`, `cua.drive.takeover`.
- **Dependencies:** [backend.browser_owner_steps](../backend.browser_owner_steps/README.md), [backend.browser_retention](../backend.browser_retention/README.md), [backend.cua_task_model](../backend.cua_task_model/README.md), [backend.durability](../backend.durability/README.md), [backend.laya_drive](../backend.laya_drive/README.md), [backend.laya_service](../backend.laya_service/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/cua_task.py](../../src/grant_agent/cua_task.py).
