# manual_laya_judge

LAYA answers a CL manual judge declared ``kind: "laya"``; the owner decides whenever LAYA abstains.

- **Public API:** `answer`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conductor.manual.laya-judges`, `outputs.changed-output.laya-verdict`.
- **Dependencies:** [backend.laya_hooks](../backend.laya_hooks/README.md), [backend.laya_service](../backend.laya_service/README.md), [backend.manual_compiler](../backend.manual_compiler/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/manual_laya_judge.py](../../src/grant_agent/manual_laya_judge.py).
