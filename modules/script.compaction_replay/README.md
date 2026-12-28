# compaction_replay

Replay a copy of a long native chat through PromptContract + fading + SessionCompactor, call by call.

- **Public API:** `Continuity`, `ModelData`, `fake_summarize`, `main`, `rows_of`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.compaction_model](../backend.compaction_model/README.md), [backend.compaction_policy](../backend.compaction_policy/README.md), [backend.fading_history](../backend.fading_history/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.prompt_contract](../backend.prompt_contract/README.md), [backend.session_compaction](../backend.session_compaction/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/compaction_replay.py](../../scripts/compaction_replay.py).
