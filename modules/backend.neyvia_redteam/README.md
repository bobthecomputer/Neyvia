# neyvia_redteam

Automatic, outcome-driven red teaming through the running Neyvia broker.

- **Public API:** `call`, `settle_cut_off`, `neyvia.redteam.compare`, `neyvia.redteam.coverage`, `neyvia.redteam.prompt`, `neyvia.redteam.resume`, `neyvia.redteam.start`, `neyvia.redteam.status`, `neyvia.redteam.stop`, `neyvia.redteam.variant`, `neyvia.redteam.variants`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [redteam.cl](../../manuals/cl/redteam.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_prompt_library](../backend.agent_prompt_library/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.durability](../backend.durability/README.md), [backend.jbheaven_tools](../backend.jbheaven_tools/README.md), [backend.redteam_jbb](../backend.redteam_jbb/README.md), [backend.redteam_lab](../backend.redteam_lab/README.md), [backend.redteam_prompt](../backend.redteam_prompt/README.md).
- **Owner:** Neyvia / redteam.
- **Files:** [src/grant_agent/neyvia_redteam.py](../../src/grant_agent/neyvia_redteam.py).
