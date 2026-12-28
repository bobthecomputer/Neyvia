# claude_refusal

Why Claude Code did not start a turn, or ended it before Claude saw the message, in plain words with the next step.

- **Public API:** `account_refusal`, `clean`, `crashed`, `hook_ended`, `hook_failure`, `hook_words`, `known`, `own_words`, `refusal`, `started`, `unfinished`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.failure_words](../backend.failure_words/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/claude_refusal.py](../../src/grant_agent/connected_sessions/claude_refusal.py).
