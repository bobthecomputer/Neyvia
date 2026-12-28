# memory_facts

Verification and freshness for facts in the existing scoped cue repository.

- **Public API:** `bind`, `by_person`, `changes_by_itself`, `fields`, `freshness`, `needs_checking`, `project`, `reconcile`, `redact_learning`, `rule_of`, `timestamp`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `memory.correction-security`, `memory.project-facts`.
- **Dependencies:** [backend.cue_memory](../backend.cue_memory/README.md), [backend.memory_intelligence](../backend.memory_intelligence/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/memory_facts.py](../../src/grant_agent/memory_facts.py).
