# registry

Adapter registry for connected sessions, and the small calls around it.

- **Public API:** `ConnectedError`, `Registry`, `as_connected`, `bounded`, `chat_names`, `chat_of_turn`, `describe`, `jsonable`, `make_session_id`, `normalize_app`, `parallel`, `parse_session_id`, `register_adapter`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.harness.catalog-sources`, `parallel.availability-retry`, `sessions.broker.refusals`, `sessions.broker.registry`, `sessions.read.no-pileup`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.harness](../backend.connected_sessions.harness/README.md), [backend.harness_registry](../backend.harness_registry/README.md), [backend.local_network_policy](../backend.local_network_policy/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/registry.py](../../src/grant_agent/connected_sessions/registry.py).
