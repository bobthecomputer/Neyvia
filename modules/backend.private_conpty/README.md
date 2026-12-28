# private_conpty

Real Windows terminals without AllocConsole or an input-desktop broker.

- **Public API:** `PrivateConPTY`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.cua_desktop](../backend.cua_desktop/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/private_conpty.py](../../src/grant_agent/private_conpty.py).
