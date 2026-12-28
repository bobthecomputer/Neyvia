# laya_host

The Neyvia backend owns the LAYA service: start it hidden, watch it, restart it, stop it with the backend.

- **Public API:** `LayaHost`, `absent`, `current_key`, `current_url`, `host_for`, `instant_ready`, `load_config`, `mark_serving`, `off`, `proven`, `refresh_installation`, `restart`, `start`, `status`, `stop`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `laya.loopback-no-proxy`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.addon_runtime](../backend.addon_runtime/README.md), [backend.laya_app_service](../backend.laya_app_service/README.md), [backend.laya_instant](../backend.laya_instant/README.md), [backend.laya_instant_ingest](../backend.laya_instant_ingest/README.md), [backend.laya_models](../backend.laya_models/README.md), [backend.laya_outcomes](../backend.laya_outcomes/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.native_access](../backend.native_access/README.md), [backend.taste_vision](../backend.taste_vision/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/laya_host.py](../../src/grant_agent/laya_host.py).
