# proofs_tool_boundaries

Focused self-checks for media/native tool boundaries; no service or desktop input.

- **Public API:** `check_ellipsis`, `check_frames`, `check_ocr`, `check_prompt_fidelity`, `check_title_guard`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.frames.storyboard`, `cua.target.identity-not-title`, `laya.look.prompt-fidelity`, `media.ellipsis.text-surface`, `media.ocr.image-coordinates`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.laya_glance_image](../backend.laya_glance_image/README.md), [backend.laya_video](../backend.laya_video/README.md), [backend.laya_vision](../backend.laya_vision/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_tool_boundaries.py](../../src/grant_agent/proofs_tool_boundaries.py).
