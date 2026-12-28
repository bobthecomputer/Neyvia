# nas_transfer

False when ``root`` is only the folder a drive leaves behind: files put there would stay on this computer.

- **Public API:** `NasTransfer`, `NasTransferError`, `candidate_tree_verification`, `discover_nas_projects_root`, `main`, `named_nas_shares`, `nas_connected`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `d.runtime.transfer.directory`, `d.runtime.transfer.file`, `d.runtime.transfer.receipt`.
- **Dependencies:** [backend.computer_identity](../backend.computer_identity/README.md), [backend.proofs_d_runtime](../backend.proofs_d_runtime/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/nas_transfer.py](../../src/grant_agent/nas_transfer.py).
