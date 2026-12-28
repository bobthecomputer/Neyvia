# proofs_judge_local

CL proof runner for the judge's local first look (manuals/cl/judge.cl, contracts judge.local.*).

- **Public API:** `chats`, `contracts`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `judge.local.damage-seen`, `judge.local.gaming-seen`, `judge.local.laya-first`, `judge.local.model-kept`, `judge.local.no-model`, `judge.local.notes-cited`, `judge.local.nothing-judged`, `judge.local.side-unhurried`, `judge.local.stray-files`, `judge.local.teach-safe`.
- **Dependencies:** [backend.trajectory_judge.__init__](../backend.trajectory_judge.__init__/README.md), [backend.trajectory_judge.admission](../backend.trajectory_judge.admission/README.md), [backend.trajectory_judge.quick](../backend.trajectory_judge.quick/README.md), [backend.trajectory_judge.trajectory](../backend.trajectory_judge.trajectory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_judge_local.py](../../src/grant_agent/proofs_judge_local.py).
