# evolver_core

Durable paired text evolution; genomes never carry evaluation authority.

- **Public API:** `EvolutionError`, `EvolverEngine`, `FrozenJudgeError`, `canonical_genome`.
- **Manual:** [hill-climb.cl](../../manuals/cl/hill-climb.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.learning_results](../backend.learning_results/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / hill-climb.
- **Files:** [src/grant_agent/evolver_core.py](../../src/grant_agent/evolver_core.py).
