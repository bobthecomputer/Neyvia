# secret_broker

Opaque, one-time secret injection over a Bitwarden-compatible vault.

- **Public API:** `SecretBrokerService`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.capability_contracts](../backend.capability_contracts/README.md), [backend.durability](../backend.durability/README.md), [backend.feature_config](../backend.feature_config/README.md), [backend.native_access](../backend.native_access/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/secret_broker.py](../../src/grant_agent/secret_broker.py).
