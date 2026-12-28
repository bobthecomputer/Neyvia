# team_tools

neyvia.team.* tools: start a team of agents in roles, read the shared board, post, direct, join, finish, check.

- **Public API:** `call`, `courier`, `deliver`, `delta`, `member_brief`, `member_route`, `serve_capture`, `start`, `ui_request`, `with_urls`, `neyvia.team.board`, `neyvia.team.check`, `neyvia.team.direct`, `neyvia.team.finish`, `neyvia.team.join`, `neyvia.team.post`, `neyvia.team.start`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [team.cl](../../manuals/cl/team.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_message](../backend.agents_message/README.md), [backend.chat_work](../backend.chat_work/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.neyvia_agentview](../backend.neyvia_agentview/README.md), [backend.neyvia_helpers](../backend.neyvia_helpers/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.team_contracts](../backend.team_contracts/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / team.
- **Files:** [src/grant_agent/team_tools.py](../../src/grant_agent/team_tools.py).
