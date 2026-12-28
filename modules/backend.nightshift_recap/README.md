# nightshift_recap

The morning recap: what happened while the owner was away, built only from saved receipts.

- **Public API:** `build`, `chat_card`, `ledger_limits`, `mark_seen`, `markdown`, `request`, `review`, `seen_at`.
- **Manual:** [manage.cl](../../manuals/cl/manage.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manage.rsi.keep-or-decline`, `mission-plan.acceptance.verify-all-parsed`, `nightshift.loop.capacity-budget`, `nightshift.loop.recap`, `nightshift.loop.recap-memory`, `nightshift.loop.recap-nights`, `nightshift.loop.recap-seen`, `nightshift.loop.review-laya-verdict`, `nightshift.org.chat-cards`, `nightshift.org.night-review`, `suggest.completion.laya-presort`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_work_team](../backend.chat_work_team/README.md), [backend.neyvia_missions](../backend.neyvia_missions/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.nightshift_ledger](../backend.nightshift_ledger/README.md), [backend.nightshift_memory](../backend.nightshift_memory/README.md), [backend.nightshift_resources](../backend.nightshift_resources/README.md), [backend.nightshift_resume](../backend.nightshift_resume/README.md), [backend.rsi_loop](../backend.rsi_loop/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / manage.
- **Files:** [src/grant_agent/nightshift_recap.py](../../src/grant_agent/nightshift_recap.py).
