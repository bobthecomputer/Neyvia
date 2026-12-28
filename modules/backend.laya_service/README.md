# laya_service

Typed advisory LAYA attachment; unavailable service never gains authority.

- **Public API:** `attach_browser`, `browser_decide`, `browser_status`, `endpoint`, `service_health`, `system1`, `triage`, `verify`, `why`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `agent-view.frames.real-run`, `autopilot.judge.laya-first`, `browser.laya.legacy-precedence`, `laya.loopback-no-proxy`, `rsi.loop.laya-decides-and-learns`, `site-policy.laya-plan`, `suggest.completion.laya-presort`, `suggest.laya.take-approved`.
- **Dependencies:** [backend.laya_client.browser_client](../backend.laya_client.browser_client/README.md), [backend.laya_client.contracts](../backend.laya_client.contracts/README.md), [backend.laya_hooks](../backend.laya_hooks/README.md), [backend.laya_host](../backend.laya_host/README.md), [backend.laya_instant](../backend.laya_instant/README.md), [backend.laya_ledger](../backend.laya_ledger/README.md), [backend.laya_models](../backend.laya_models/README.md), [backend.learning_results](../backend.learning_results/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/laya_service.py](../../src/grant_agent/laya_service.py).
