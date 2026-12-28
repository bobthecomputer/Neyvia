# operation_adapters

Trusted local postcondition adapters for operations with inspectable state.

- **Public API:** `ApplicationRegisterAdapter`, `SkillLiveIterateAdapter`, `WorkStateAdapter`, `WorkspaceWriteAdapter`, `adapter_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [tools-depth.cl](../../manuals/cl/tools-depth.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `tools-depth.workspace-edit`.
- **Dependencies:** [backend.adaptive_work](../backend.adaptive_work/README.md), [backend.file_links](../backend.file_links/README.md), [backend.neyvia_image_verification](../backend.neyvia_image_verification/README.md), [backend.scene_core.__init__](../backend.scene_core.__init__/README.md), [backend.skill_iteration](../backend.skill_iteration/README.md), [backend.text_encoding](../backend.text_encoding/README.md), [backend.workspace_lines](../backend.workspace_lines/README.md), [backend.workspace_patches](../backend.workspace_patches/README.md).
- **Owner:** Neyvia / tools-depth.
- **Files:** [src/grant_agent/operation_adapters.py](../../src/grant_agent/operation_adapters.py).
