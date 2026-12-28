# neyvia_sidebar_cleanup

One backend policy and archive guard shared by people, tools and maintenance.

- **Public API:** `archive_decision`, `automatic_tick`, `call`, `guard_archive`, `session_row`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [sidebar.cl](../../manuals/cl/sidebar.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.archive.owner-read-only`, `chat.archive.stored-native`, `sidebar.policy.saved`, `sidebar.tidy.archive-undo`.
- **Dependencies:** [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.connected_sessions.sidebar_cleanup](../backend.connected_sessions.sidebar_cleanup/README.md), [backend.neyvia_settings](../backend.neyvia_settings/README.md).
- **Owner:** Neyvia / sidebar.
- **Files:** [src/grant_agent/neyvia_sidebar_cleanup.py](../../src/grant_agent/neyvia_sidebar_cleanup.py).
