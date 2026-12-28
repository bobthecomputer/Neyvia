# agent_prompt_library

Durable, validated role prompts for Neyvia agent lanes.

- **Public API:** `compiled_role_prompt`, `has_authored_prompt`, `load_prompt_library`, `reset_prompt_library`, `save_prompt_library`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `control.prompts-composition`, `control.prompts-durable`.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.proofs_a_control](../backend.proofs_a_control/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/agent_prompt_library.py](../../src/grant_agent/agent_prompt_library.py).
