# connections_auth

Provider-owned sign-in sessions, shared by Connections, onboarding and the mod.

- **Public API:** `Signin`, `browser_environment`, `cancel`, `descriptor`, `enter_code`, `offer`, `safe_url`, `snapshot`, `start`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.signin.generic`.
- **Dependencies:** [backend.antigravity_acp](../backend.antigravity_acp/README.md), [backend.connected_sessions.claude_login](../backend.connected_sessions.claude_login/README.md), [backend.person_windows](../backend.person_windows/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connections_auth.py](../../src/grant_agent/connections_auth.py).
