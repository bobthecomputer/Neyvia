# trusted_folders

Folders the owner trusts once, so a Claude Code chat started in them never waits at "Do you trust this folder?".

- **Public API:** `add`, `command`, `cover`, `folders`, `remove`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `packs.trusted-folders`.
- **Dependencies:** [backend.connected_sessions.claude_trust](../backend.connected_sessions.claude_trust/README.md), [backend.durability](../backend.durability/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.project_programs](../backend.project_programs/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/trusted_folders.py](../../src/grant_agent/trusted_folders.py).
