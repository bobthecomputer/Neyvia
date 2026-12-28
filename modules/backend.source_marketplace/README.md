# source_marketplace

Developer-source apps and mods on the existing marketplace catalog and host.

- **Public API:** `SourceMarketplace`, `access_text`, `apart_key`, `authorize_app`, `handle_command`, `serve_sdk`, `source_access_reason`, `neyvia.marketplace.get`, `neyvia.marketplace.install`, `neyvia.marketplace.list`, `neyvia.marketplace.read`, `neyvia.marketplace.reinstall`, `neyvia.marketplace.remove`, `neyvia.marketplace.restore`, `neyvia.marketplace.rollback`, `neyvia.marketplace.set`, `neyvia.marketplace.update`.
- **Manual:** [modules.cl](../../manuals/cl/modules.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.mod-lifecycle`, `rsi.store.private-listing-owner-publish`, `store.broken-mod.isolated`, `store.bundled-mod.switch`, `store.rollback.saved-copy`, `store.signed-package.evidence`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.manuals](../backend.cl.manuals/README.md), [backend.durability](../backend.durability/README.md), [backend.marketplace_catalog](../backend.marketplace_catalog/README.md), [backend.marketplace_host_adapters](../backend.marketplace_host_adapters/README.md), [backend.module_marketplace](../backend.module_marketplace/README.md), [backend.module_plugins](../backend.module_plugins/README.md), [backend.outgoing](../backend.outgoing/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / modules.
- **Files:** [src/grant_agent/source_marketplace.py](../../src/grant_agent/source_marketplace.py).
