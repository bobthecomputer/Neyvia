# evolve_gate

Plan-25 target adapter: the P22 release gate (``scripts/gate.py``) as an evolvable task.

- **Public API:** `GateTarget`, `git`, `make_rename_tree`, `sha`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.worker.wall`.
- **Dependencies:** [backend.git_look](../backend.git_look/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/evolve_gate.py](../../src/grant_agent/evolve_gate.py).
