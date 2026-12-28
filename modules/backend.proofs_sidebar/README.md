# proofs_sidebar

Contracts for the sidebar (plan 37 B8): the chat list's own reads, Sort into subject folders (preview, confirm, undo),

- **Public API:** `check_model_missing`, `check_policy`, `check_sort`, `check_state`, `check_tidy`, `fixture_encoder`, `install_fixture`, `real_model_installed`, `self_check`, `sorting_model`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `sidebar.policy.saved`, `sidebar.sort.model-missing`, `sidebar.sort.preview-confirm-undo`, `sidebar.state.observed`, `sidebar.tidy.archive-undo`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.sidebar_tidy_effects](../backend.cl.sidebar_tidy_effects/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.external_chat_inventory](../backend.external_chat_inventory/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md), [backend.neyvia_sidebar_semantics](../backend.neyvia_sidebar_semantics/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.proofs_local_session_fixture](../backend.proofs_local_session_fixture/README.md), [backend.sidebar_model_assets](../backend.sidebar_model_assets/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_sidebar.py](../../src/grant_agent/proofs_sidebar.py).
