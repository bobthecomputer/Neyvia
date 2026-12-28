# fix_checks

Fixed bugs become contracts (plan 41, idea 43).

- **Public API:** `claude_full_access_mode`, `claude_rejected_argument_named`, `fuzzy_glance_rule`, `media_tickets_revoked_on_logout`, `run`, `search_no_match_exit_code`, `stopping_plan_settles_stopped`, `summary_negation_and_exit_code`, `walled_worker_root_marked`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `fix.claude-argument-named`, `fix.claude-full-access`, `fix.fuzzy-glance`, `fix.media-logout`, `fix.plan-stopping`, `fix.search-no-match`, `fix.summary-negation`, `fix.walled-root`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.claude_stream](../backend.connected_sessions.claude_stream/README.md), [backend.connected_sessions.model](../backend.connected_sessions.model/README.md), [backend.orchestration_planner](../backend.orchestration_planner/README.md), [backend.summary_meaning](../backend.summary_meaning/README.md), [backend.tool_repair](../backend.tool_repair/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/fix_checks.py](../../src/grant_agent/fix_checks.py).
