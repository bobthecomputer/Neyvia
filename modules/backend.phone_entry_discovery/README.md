# phone_entry_discovery

Read-only network discovery, retaining the last verified shared address locally.

- **Public API:** `PhoneEntryContractError`, `contract`, `find_entry`, `probe_nodes`, `refresh_phone_entry`, `shared_phone_entry`, `validate_phone_url`.
- **Manual:** [cross-pc.cl](../../manuals/cl/cross-pc.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `devices.phone-entry-pcs-only`.
- **Dependencies:** [backend.connected_device_inventory](../backend.connected_device_inventory/README.md), [backend.durability](../backend.durability/README.md), [backend.phone_entry](../backend.phone_entry/README.md).
- **Owner:** Neyvia / cross-pc.
- **Files:** [src/grant_agent/phone_entry_discovery.py](../../src/grant_agent/phone_entry_discovery.py).
