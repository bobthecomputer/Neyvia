# neyvia_desktop_update

Stage a local desktop build. Finishing it belongs to the desktop, never the service.

- **Public API:** `authorize_candidate`, `build_status`, `digest`, `finish_legacy`, `inputs`, `note_no_window`, `prepare`, `prepare_after_apply`, `read`, `run_build`, `save_build_settings`, `settings_dir`, `state_path`, `status`, `unchanged_digest`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.contract_resources](../backend.contract_resources/README.md), [backend.durability](../backend.durability/README.md), [backend.neyvia_apply](../backend.neyvia_apply/README.md), [backend.person_windows](../backend.person_windows/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_desktop_update.py](../../src/grant_agent/neyvia_desktop_update.py).
