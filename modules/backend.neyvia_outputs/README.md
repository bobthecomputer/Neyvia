# neyvia_outputs

Published outputs share the workspace bus, durable identity and guarded previews.

- **Public API:** `call`, `caller_chat`, `failure`, `fit_metadata`, `get`, `handle_command`, `judge_change`, `listing`, `publish`, `neyvia.artifact.get`, `neyvia.artifact.list`, `neyvia.artifact.open`, `neyvia.artifact.publish`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [local-app-open.cl](../../manuals/cl/local-app-open.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [outputs.cl](../../manuals/cl/outputs.cl), [workspace.cl](../../manuals/cl/workspace.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.chat.outputs`, `manual-checks.outputs.published-and-opened`, `media-review.large-metadata`, `outputs.backend-publication-byte-recovery`, `outputs.changed-output.laya-verdict`, `p22.image-studio.pixel-edit-journey`, `p22.workspace.output-journey`.
- **Dependencies:** [backend.chat_work](../backend.chat_work/README.md), [backend.cl.renderer_effects](../backend.cl.renderer_effects/README.md), [backend.connected_sessions.claude_items](../backend.connected_sessions.claude_items/README.md), [backend.durability](../backend.durability/README.md), [backend.laya_service](../backend.laya_service/README.md), [backend.neyvia_files_tools](../backend.neyvia_files_tools/README.md), [backend.neyvia_panes](../backend.neyvia_panes/README.md), [backend.neyvia_voice](../backend.neyvia_voice/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.sfx_review](../backend.sfx_review/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/neyvia_outputs.py](../../src/grant_agent/neyvia_outputs.py).
