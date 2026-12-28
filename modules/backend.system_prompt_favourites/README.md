# system_prompt_favourites

Favourite system prompts: save a Chat prompt under a name, find it again, switch to it in one click.

- **Public API:** `agent_addition`, `agent_addition_file`, `call`, `favourites`, `guess_name`, `read`, `remove`, `save`, `store_path`, `use`, `neyvia.system_prompts.list`, `neyvia.system_prompts.read`, `neyvia.system_prompts.remove`, `neyvia.system_prompts.save`, `neyvia.system_prompts.use`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [system-prompts.cl](../../manuals/cl/system-prompts.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `prompts.entry.one-click`, `prompts.favourites.store`, `prompts.favourites.use`.
- **Dependencies:** [backend.agent_prompt_library](../backend.agent_prompt_library/README.md), [backend.durability](../backend.durability/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / system-prompts.
- **Files:** [src/grant_agent/system_prompt_favourites.py](../../src/grant_agent/system_prompt_favourites.py).
