# agent_questions

Durable operator questions for agent runs.

- **Public API:** `admission_fence`, `adopt_stranded`, `answer_pending_question`, `answer_question`, `belongs_to_conversation`, `conversation_question_roots`, `expire_question`, `list_questions`, `question_context`, `question_root`, `request_question`, `resume_context`, `settle_or_request`, `store_path`, `supersede_question`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `control.native-question-answer`, `control.native-question-mcp`, `control.questions-durable`, `control.questions-immutable`, `control.questions-read-unguarded`, `control.questions-session`, `native.blocked-escalates`, `site-policy.one-question`, `trust.question-settled`, `verify.needs-you.stale-resolved`.
- **Dependencies:** [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.proofs_a_control](../backend.proofs_a_control/README.md), [backend.question_context](../backend.question_context/README.md), [backend.shown_text](../backend.shown_text/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_visibility](../backend.ui_visibility/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/agent_questions.py](../../src/grant_agent/agent_questions.py).
