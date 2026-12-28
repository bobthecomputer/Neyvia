# neyvia_image_generate

Image generation through the Codex CLI's own built-in image tool.

- **Public API:** `codex_arguments`, `codex_cli_status`, `generate_image`, `generated_artifact`, `list_jobs`, `prepare_edit_input`, `provider_state`, `sweep_stale_jobs`.
- **Manual:** [image-studio.cl](../../manuals/cl/image-studio.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.edit.canvas-attachment`, `image.generate.deadline`, `image.generate.job-settled`, `image.generate.preflight`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.mod_call_lanes](../backend.mod_call_lanes/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / image-studio.
- **Files:** [src/grant_agent/neyvia_image_generate.py](../../src/grant_agent/neyvia_image_generate.py).
