# overseer

The light overseer of a pack: the sessions one chat started with helper.start (a team's members too).

- **Public API:** `all_records`, `checkout`, `clash_words`, `files_picture`, `floor_gb`, `folder_files`, `hold`, `hold_for`, `joined`, `no_answer`, `plan_hold`, `plan_lines`, `probe`, `recap_text`, `release`, `tick`, `tokens`, `trouble`, `view`, `waiting_thing`, `watch`, `words`, `writer_clash`, `writes`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `packs.holds`, `packs.one-writer`, `packs.replay.hung-app`, `packs.replay.silent-folder`, `packs.replay.stuck-approval`, `packs.replay.used-left`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.danger_access](../backend.danger_access/README.md), [backend.installed_browser](../backend.installed_browser/README.md), [backend.neyvia_helpers](../backend.neyvia_helpers/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_resources](../backend.nightshift_resources/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.usage_report](../backend.usage_report/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/overseer.py](../../src/grant_agent/overseer.py).
