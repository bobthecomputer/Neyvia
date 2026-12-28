# prompt_amplifier

Revision-bound rough-prompt preparation before a connected agent turn.

- **Public API:** `PromptAmplifier`, `call`, `for_agent`, `handle_command`, `minimal_edits`, `render_cl`, `render_minimal`, `render_prompt`, `service_for`, `neyvia.prompt.amplify`, `neyvia.prompt.edit`, `neyvia.prompt.get`.
- **Manual:** [awareness.cl](../../manuals/cl/awareness.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.prompt_coverage](../backend.prompt_coverage/README.md), [backend.prompt_improver](../backend.prompt_improver/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.transition_memory](../backend.transition_memory/README.md).
- **Owner:** Neyvia / awareness.
- **Files:** [src/grant_agent/prompt_amplifier.py](../../src/grant_agent/prompt_amplifier.py).
