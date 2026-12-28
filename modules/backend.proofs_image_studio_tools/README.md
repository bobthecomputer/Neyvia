# proofs_image_studio_tools

Exercise the Image Studio working tools on synthetic pixels: inpainting, hill climbing, asset sets, 3D, jobs.

- **Public API:** `Witness`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.assets.manifest`, `image.assets.tileable-continuity`, `image.checks.bound`, `image.cl.apostrophe`, `image.gameart.downscale-target`, `image.gameart.toward-asset`, `image.generate.agent-request`, `image.generate.project-approval`, `image.hillclimb.best-of`, `image.hillclimb.budget-bounded`, `image.hillclimb.finish`, `image.hillclimb.ladder`, `image.hillclimb.queue-budget`, `image.hillclimb.unjudged-kept`, `image.history.locked-navigation`, `image.job-effects`, `image.laya.check`, `image.model3d.blender-asset`, `image.model3d.one-step`, `image.open.attachment-import`, `image.procedures.options`, `image.procedures.own-effects`, `image.studio.cancel-keeps-candidate`, `image.studio.inpaint-protected`, `image.studio.job-settled`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.__init__](../backend.cl.__init__/README.md), [backend.cl.parser](../backend.cl.parser/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.neyvia_cl](../backend.neyvia_cl/README.md), [backend.neyvia_ecosystem](../backend.neyvia_ecosystem/README.md), [backend.neyvia_gateway](../backend.neyvia_gateway/README.md), [backend.neyvia_image_approval](../backend.neyvia_image_approval/README.md), [backend.neyvia_image_tools](../backend.neyvia_image_tools/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.scene_core.game_art](../backend.scene_core.game_art/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_image_studio_tools.py](../../src/grant_agent/proofs_image_studio_tools.py).
