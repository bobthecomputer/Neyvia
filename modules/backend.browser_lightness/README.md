# browser_lightness

Paul's own browser, light: one shared engine, freezing and sleeping tabs out of sight, auto-archive, folders.

- **Public API:** `archive`, `awake_reason`, `engine_fields`, `engine_root`, `finish`, `forget`, `frame`, `frame_path`, `idle_seconds`, `note_layout`, `queue_sleep`, `remember_closed`, `request`, `restore`, `settings`, `share_engine`, `shares_engine`, `shown_ids`, `sleep_idle`, `sleep_now`, `sweep`, `touch`, `view`, `wake_fields`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/browser_lightness.py](../../src/grant_agent/browser_lightness.py).
