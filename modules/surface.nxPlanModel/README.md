# nxPlanModel

An agent's own checklist (Claude Code's todos and tasks, Codex's plan, a Neyvia run's plan).

- **Public API:** `applyPlanOp`, `planFromPage`, `planOf`, `planProgress`, `showChecklist`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.fix.stale-checklist`, `p22.agents.checklist-dashboard-journey`, `plan.applyPlanOp`, `plan.planFromPage`, `plan.planOf`, `plan.planProgress`, `plan.showChecklist`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxPlanModel.
- **Files:** [web/src/neyvia/next/nxPlanModel.js](../../web/src/neyvia/next/nxPlanModel.js).
