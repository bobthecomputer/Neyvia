# verification

``path`` to stand between "..." in a shell line. A POSIX shell still reads $(...) and `...` there, and a project

- **Public API:** `VerificationRunner`, `detect_default_verification_commands`, `shell_text`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sv.verification.discovery`, `sv.verification.normalize`, `sv.verification.result`.
- **Dependencies:** [backend.models](../backend.models/README.md), [backend.proofs_e_sv](../backend.proofs_e_sv/README.md), [backend.safety](../backend.safety/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/verification.py](../../src/grant_agent/verification.py).
