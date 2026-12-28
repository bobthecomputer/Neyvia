# local_network_policy

Application egress boundary. Loopback services remain usable; children fail closed.

- **Public API:** `LocalOnlyError`, `active_children`, `check_address`, `check_internet`, `child_inventory`, `child_start`, `enabled`, `install`, `install_for_worker`, `local_worker_start`, `loopback`, `model_address_stays_here`, `refuse`, `register_idle_child`, `release`, `resume`, `status`, `stays_here`, `stop_child`, `stop_idle_children`, `transition`, `web_address_stays_here`, `when_turned_off`, `worker_policy`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `d.host.policy-owner`, `d.host.policy-root`, `d.host.policy-startup`.
- **Dependencies:** [backend.browser_site_policy](../backend.browser_site_policy/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md), [backend.proofs_d_host](../backend.proofs_d_host/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/local_network_policy.py](../../src/grant_agent/local_network_policy.py).
