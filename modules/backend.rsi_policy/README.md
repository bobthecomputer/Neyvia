# rsi_policy

The owner's policy for the self-improvement loop (plan 36 B6): off by default, switched on by the owner only.

- **Public API:** `call`, `next_nightly`, `read`, `run_nightly`, `run_watch`, `set_policy`, `tick`, `view`, `neyvia.rsi.policy`, `neyvia.rsi.policy_set`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rsi.policy.nightly-dormant-builds`, `rsi.policy.off-by-default`, `rsi.policy.off-stops-runs`, `rsi.policy.switch-row`, `rsi.policy.watch-cadence`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_sidebar_cleanup](../backend.neyvia_sidebar_cleanup/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.rsi_loop](../backend.rsi_loop/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/rsi_policy.py](../../src/grant_agent/rsi_policy.py).
