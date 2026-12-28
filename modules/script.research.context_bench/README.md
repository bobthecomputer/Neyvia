# context_bench

Private, resumable long-chat context research. Never run --full before lane review.

- **Public API:** `Calls`, `Policies`, `ProviderUnavailable`, `RecallLookup`, `aggregate`, `answer_probe`, `authored`, `bootstrap`, `call_cost`, `check_storage`, `checkpoints`, `codex_users`, `digest`, `dumps`, `json_default`, `main`, `make_probes`, `mask`, `norm`, `normalize`, `opencode_recent`, `opencode_shorten`, `opencode_split`, `prepare`, `provenance`, `read`, `run`, `save`, `score`, `storage_bytes`, `text`, `transcript`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_context](../backend.chat_context/README.md), [backend.compaction_policy](../backend.compaction_policy/README.md), [backend.connected_recall](../backend.connected_recall/README.md), [backend.context_window](../backend.context_window/README.md), [backend.continuity_capsule](../backend.continuity_capsule/README.md), [backend.fading_history](../backend.fading_history/README.md), [backend.fading_tools](../backend.fading_tools/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.neyvia_connections](../backend.neyvia_connections/README.md), [backend.session_compaction](../backend.session_compaction/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/research/context_bench.py](../../scripts/research/context_bench.py).
