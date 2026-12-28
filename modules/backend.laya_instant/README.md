# laya_instant

Local episodic learning: lessons take effect at once, with frozen encoders and no training.

- **Public API:** `Episodes`, `canonical`, `encode`, `encoder`, `episode_scope`, `input_key`, `latest_episodes`, `lesson`, `names_file`, `nearest`, `plain`, `query`, `replayable`, `routing_encoder`, `store`, `whose`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `runtime.memory-retention`, `site-policy.answer-remembered`, `suggest.laya.learns-owner-decisions`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.durability](../backend.durability/README.md), [backend.laya_curriculum](../backend.laya_curriculum/README.md), [backend.laya_hooks](../backend.laya_hooks/README.md), [backend.laya_host](../backend.laya_host/README.md), [backend.laya_models](../backend.laya_models/README.md), [backend.laya_outcomes](../backend.laya_outcomes/README.md), [backend.learning_results](../backend.learning_results/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.taste_vision](../backend.taste_vision/README.md).
- **Owner:** Neyvia / suggest.
- **Files:** [src/grant_agent/laya_instant.py](../../src/grant_agent/laya_instant.py).
