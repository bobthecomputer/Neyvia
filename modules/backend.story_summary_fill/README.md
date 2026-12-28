# story_summary_fill

Write chat summaries in the background for the chats a person is likely to look at.

- **Public API:** `candidates`, `one_pass`, `start`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.summary.appears-or-says-why`.
- **Dependencies:** [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_story](../backend.connected_story/README.md), [backend.connected_story_account](../backend.connected_story_account/README.md), [backend.connected_story_summary](../backend.connected_story_summary/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/story_summary_fill.py](../../src/grant_agent/story_summary_fill.py).
