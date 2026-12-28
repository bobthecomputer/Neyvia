# memory_capture

Quote-backed learning from finished turns, away from the reply path.

- **Public API:** `action_markers`, `boundary_text`, `capture`, `enabled`, `global_context`, `maintain_procedures`, `person_messages`, `project_runs`, `route_for_run`, `said_in_chat`, `schedule`, `sensitive`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `memory.automatic-procedures`, `memory.person-capture`, `memory.said-saved-row`.
- **Dependencies:** [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.harness_mod_sessions](../backend.harness_mod_sessions/README.md), [backend.learn_after_run](../backend.learn_after_run/README.md), [backend.local_models](../backend.local_models/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.memory_scope](../backend.memory_scope/README.md), [backend.project_brief](../backend.project_brief/README.md), [backend.prompt_improver](../backend.prompt_improver/README.md), [backend.reading_freshness](../backend.reading_freshness/README.md), [backend.research](../backend.research/README.md), [backend.said_memory](../backend.said_memory/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.task_memory](../backend.task_memory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/memory_capture.py](../../src/grant_agent/memory_capture.py).
