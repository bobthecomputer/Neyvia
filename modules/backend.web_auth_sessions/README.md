# web_auth_sessions

Durable storage for web account sessions.

- **Public API:** `WebAuthSessions`, `session_id`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `neyvia-core.account-session-binding`, `neyvia-core.unused-sign-in-expiry`, `proofs-e-wz.auth-issuance`, `proofs-e-wz.auth-rejection`, `proofs-e-wz.auth-renewal`.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.proofs_d_neyvia](../backend.proofs_d_neyvia/README.md), [backend.proofs_e_wz](../backend.proofs_e_wz/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.storage_trouble](../backend.storage_trouble/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/web_auth_sessions.py](../../src/grant_agent/web_auth_sessions.py).
