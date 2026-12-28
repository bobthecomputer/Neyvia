# team_room

Team: agents working live together in named roles on one shared board (neyvia.team.*).

- **Public API:** `Courier`, `bind_member`, `board`, `create`, `direct`, `finish`, `load`, `make_captures`, `mutate`, `post`, `push_text`, `recent`, `record_push`, `require`, `role_of_chat`, `route`, `team_dir`, `teams_dir`, `wait_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [team.cl](../../manuals/cl/team.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.change_checks](../backend.change_checks/README.md), [backend.installed_browser](../backend.installed_browser/README.md).
- **Owner:** Neyvia / team.
- **Files:** [src/grant_agent/team_room.py](../../src/grant_agent/team_room.py).
