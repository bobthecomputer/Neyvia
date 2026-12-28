# app_sdk

Generated apps with a shared state bridge and observer-backed CL 1.1 goals.

- **Public API:** `AppBrowser`, `action_app`, `allowed`, `app_lock`, `build_app`, `bundle_runtime`, `cl_modules`, `commit_api`, `confined`, `describe_app`, `descriptor`, `install_details`, `local_url`, `new_app`, `read`, `runtime_modules`, `source_hashes`, `state_api`, `state_app`, `template_of`, `verify_app`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `app-sdk.templates`, `p22.sdk-state`, `rsi.tool.created-from-gap`.
- **Dependencies:** [backend.cua_native](../backend.cua_native/README.md), [backend.durability](../backend.durability/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.perception_browser](../backend.perception_browser/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.rust_tools](../backend.rust_tools/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / nightshift-loop.
- **Files:** [src/grant_agent/app_sdk.py](../../src/grant_agent/app_sdk.py).
