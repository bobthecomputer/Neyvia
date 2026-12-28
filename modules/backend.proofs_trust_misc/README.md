# proofs_trust_misc

CL observers for the d19 trust boundaries; headless, no audio or real accounts.

- **Public API:** `browser_case`, `check_computer`, `computer_case`, `computer_fixture`, `connection_fixture`, `connections_case`, `dictation_case`, `dictation_fixture`, `lab_case`, `lab_fixture`, `require`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.access.bound-observation`, `dictation.browser.local-only`, `lab.snapshot.observed`, `laya.computer-use.receipts`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.capability_service](../backend.capability_service/README.md), [backend.kernel_helpers](../backend.kernel_helpers/README.md), [backend.neyvia_connections](../backend.neyvia_connections/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proofs_a_capabilities](../backend.proofs_a_capabilities/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_trust_misc.py](../../src/grant_agent/proofs_trust_misc.py).
