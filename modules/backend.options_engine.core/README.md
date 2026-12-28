# core

Forced method divergence, frozen checking and the better-options adapter.

- **Public API:** `ModelCall`, `creativity_report`, `design_calibration`, `fill_gaps`, `for_better_options`, `generate`, `pick`, `sync_picks`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `options-engine.archive-best`, `options-engine.cold-start`, `options-engine.data-level`, `options-engine.interface-shape`, `options-engine.laya-fallback`, `options-engine.near-duplicate-rejection`, `options-engine.pick-memory`, `options-engine.settled-choice`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.autopilot_model](../backend.autopilot_model/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.creative_guard](../backend.creative_guard/README.md), [backend.evolver_core](../backend.evolver_core/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.options_engine.__init__](../backend.options_engine.__init__/README.md), [backend.options_engine.archive](../backend.options_engine.archive/README.md), [backend.options_engine.judges.__init__](../backend.options_engine.judges.__init__/README.md), [backend.options_engine.judges.design](../backend.options_engine.judges.design/README.md), [backend.options_engine.laya_bridge](../backend.options_engine.laya_bridge/README.md), [backend.options_engine.novelty](../backend.options_engine.novelty/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.task_memory](../backend.task_memory/README.md), [backend.transition_memory](../backend.transition_memory/README.md), [backend.version_loop](../backend.version_loop/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/options_engine/core.py](../../src/grant_agent/options_engine/core.py).
