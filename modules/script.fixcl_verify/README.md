# fixcl_verify

Real FIXCL CL-host, HTTP/plugin and spawned stdio journeys on disposable state.

- **Public API:** `bind_fixture_broker`, `case_lines`, `case_passed`, `continuation`, `environment`, `fixture_approval`, `guards`, `main`, `manual_uses`, `percentile`, `prepare_case`, `read_transports`, `select_cases`, `setup_open_count`, `source_hashes`, `spawned_case`, `typed_projection`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.cl.effects](../backend.cl.effects/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.neyvia_mcp_stdio](../backend.neyvia_mcp_stdio/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_credential_guard](../backend.proof_credential_guard/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/fixcl_verify.py](../../scripts/fixcl_verify.py).
