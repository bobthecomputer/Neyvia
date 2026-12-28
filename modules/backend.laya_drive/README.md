# laya_drive

Shared System-1 driver. Perception, grants and effects stay with surface adapters.

- **Public API:** `Driver`, `autonomous`, `drive_summary`, `plain_line`.
- **Manual:** [efficiency.cl](../../manuals/cl/efficiency.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser-drive.accounting`, `laya-drive.exact`, `laya-drive.owner-wall`, `laya-drive.postcheck`, `laya.tokens.counted`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.durability](../backend.durability/README.md), [backend.laya_instant](../backend.laya_instant/README.md), [backend.laya_ledger](../backend.laya_ledger/README.md).
- **Owner:** Neyvia / efficiency.
- **Files:** [src/grant_agent/laya_drive.py](../../src/grant_agent/laya_drive.py).
