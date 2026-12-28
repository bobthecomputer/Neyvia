# private_pty

A terminal on a Mac: the program runs on a pseudo-terminal of its own, in a session of its own.

- **Public API:** `PrivatePty`, `programs_hear_ctrl_c`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.proof_credential_guard](../backend.proof_credential_guard/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/private_pty.py](../../src/grant_agent/private_pty.py).
