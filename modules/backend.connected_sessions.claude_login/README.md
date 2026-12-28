# claude_login

Claude Code's own sign-in, finished from any device.

- **Public API:** `CliLogin`, `remember_auth`, `remember_cli_answer`, `seen_auth`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.claude.one-sign-in`, `providers.claude.login`.
- **Dependencies:** [backend.connected_sessions.claude_stream](../backend.connected_sessions.claude_stream/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.model_catalog](../backend.model_catalog/README.md), [backend.person_windows](../backend.person_windows/README.md), [backend.proofs_a_providers](../backend.proofs_a_providers/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/claude_login.py](../../src/grant_agent/connected_sessions/claude_login.py).
