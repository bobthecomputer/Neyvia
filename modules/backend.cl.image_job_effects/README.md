# image_job_effects

CL effect family for Image Studio's working half (plan 37, B14): jobs, upscale and stopping a job.

- **Public API:** `checks_for`, `readonly`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.generate.agent-request`, `image.job-effects`.
- **Dependencies:** [backend.neyvia_image_studio](../backend.neyvia_image_studio/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/cl/image_job_effects.py](../../src/grant_agent/cl/image_job_effects.py).
