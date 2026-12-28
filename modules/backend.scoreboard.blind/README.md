# blind

Blind paired runs: same tasks, same model, isolated copies, committed shuffle.

- **Public API:** `cards`, `inspect`, `ledger_row`, `lock`, `now`, `parse_reply`, `pick`, `produce`, `read`, `reveal`, `save`, `start`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.codex_app_server_stream](../backend.codex_app_server_stream/README.md), [backend.neyvia_agent](../backend.neyvia_agent/README.md), [backend.report_cards](../backend.report_cards/README.md), [backend.scoreboard.records](../backend.scoreboard.records/README.md), [backend.turn_loop](../backend.turn_loop/README.md), [backend.usage_report](../backend.usage_report/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/scoreboard/blind.py](../../src/grant_agent/scoreboard/blind.py).
