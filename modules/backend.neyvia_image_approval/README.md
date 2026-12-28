# neyvia_image_approval

Request approval before an image effect enters the durable mutation ledger.

- **Public API:** `for_gateway`, `preflight`, `project_key`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.generate.project-approval`.
- **Dependencies:** [backend.neyvia_image_tools](../backend.neyvia_image_tools/README.md), [backend.neyvia_ui_client](../backend.neyvia_ui_client/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_image_approval.py](../../src/grant_agent/neyvia_image_approval.py).
