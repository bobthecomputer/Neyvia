# runtime_auto_update

The package an ``npm install -g <package>@latest`` update command installs.

- **Public API:** `blocked_tool_update`, `ensure_runtime_auto_update`, `executable_in_use`, `forget_held_release`, `held_release`, `hold_release`, `keep_tools_updated`, `latest_runtime_auto_update_receipt`, `npm_package_dir`, `npm_package_of`, `npm_payload_files`, `npm_update_release`, `record_tool_update`, `reported_version_error`, `runtime_auto_update_receipt_path`, `runtime_in_use`, `tool_update_admission`, `update_tools_when_due`, `update_user_global_clis`, `user_cli_update_receipt_path`, `user_npm_prefix`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sv.update.package-parse`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cli_installer](../backend.cli_installer/README.md), [backend.cluster](../backend.cluster/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connections_install](../backend.connections_install/README.md), [backend.durability](../backend.durability/README.md), [backend.model_catalog](../backend.model_catalog/README.md), [backend.models](../backend.models/README.md), [backend.proofs_e_sv](../backend.proofs_e_sv/README.md), [backend.runtime_updates](../backend.runtime_updates/README.md), [backend.runtimes.__init__](../backend.runtimes.__init__/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.work_running](../backend.work_running/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtime_auto_update.py](../../src/grant_agent/runtime_auto_update.py).
