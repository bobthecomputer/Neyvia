# working_memory

Durable, bounded working memory for long-running Neyvia missions.

- **Public API:** `WorkingMemoryStore`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.working-memory-continuity`.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.search_words](../backend.search_words/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/working_memory.py](../../src/grant_agent/working_memory.py).
