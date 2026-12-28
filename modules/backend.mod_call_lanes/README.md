# mod_call_lanes

Admission for tool calls that arrive over HTTP (the Claude Code mod route, lanes' ntool.py).

- **Public API:** `CallerLeft`, `FifoPool`, `caller_left`, `heavy_slot`, `is_heavy`, `socket_gone`, `state`, `waiting_turn`, `within`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `cl.answers-in-time`.
- **Dependencies:** [backend.neyvia_image_generate](../backend.neyvia_image_generate/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/mod_call_lanes.py](../../src/grant_agent/mod_call_lanes.py).
