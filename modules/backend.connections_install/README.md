# connections_install

Consented, hidden harness installation; progress and receipts share the Connections card.

- **Public API:** `approve_and_install`, `command`, `dismiss_install`, `environment`, `install`, `install_package`, `installable`, `needs_own_node`, `node_is_missing`, `open_question`, `prerequisite`, `progress`, `run_hidden`, `update_installed`, `update_label`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.install.lifecycle`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cli_catalog](../backend.cli_catalog/README.md), [backend.cli_installer](../backend.cli_installer/README.md), [backend.component_install](../backend.component_install/README.md), [backend.connections_catalog](../backend.connections_catalog/README.md), [backend.harness_auth_inventory](../backend.harness_auth_inventory/README.md), [backend.neyvia_connections](../backend.neyvia_connections/README.md), [backend.runtime_auto_update](../backend.runtime_auto_update/README.md), [backend.runtime_updates](../backend.runtime_updates/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_update_question](../backend.tool_update_question/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connections_install.py](../../src/grant_agent/connections_install.py).
