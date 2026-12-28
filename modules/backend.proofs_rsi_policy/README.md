# proofs_rsi_policy

Nightly self-improvement policy contracts (plan 36 B6): the owner's policy for the RSI loop, off by default.

- **Public API:** `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rsi.policy.manual-checks`, `rsi.policy.memory-records`, `rsi.policy.nightly-dormant-builds`, `rsi.policy.off-by-default`, `rsi.policy.off-stops-runs`, `rsi.policy.switch-row`, `rsi.policy.watch-cadence`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.neyvia_sidebar_cleanup](../backend.neyvia_sidebar_cleanup/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proofs_nightshift_loop](../backend.proofs_nightshift_loop/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_rsi_policy.py](../../src/grant_agent/proofs_rsi_policy.py).
