# nx_promote

Promote sandbox work (Neyvia-next) into the main working tree, gated and reversible.

- **Public API:** `RestartNeeded`, `apply`, `build_release`, `changed_paths`, `copy_release_scripts`, `main`, `package_browser_admission`, `plan`, `prepare_restart`, `release_self_check`, `restart_supervisor`, `rollback`, `run_gate`, `serve`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser.release.admission`, `codex.host.commands-survive-restart`, `connected.run.agent-gone`, `release.web-source`, `switch.after-check-wired`, `switch.gives-up-early`, `switch.helpers-not-turns`, `update.apply.stale-manuals-refused`, `verify.release.carries-self-check`.
- **Dependencies:** [backend.after_switch](../backend.after_switch/README.md), [backend.browser_obscura](../backend.browser_obscura/README.md), [backend.live_change_guard](../backend.live_change_guard/README.md), [backend.neyvia_apply](../backend.neyvia_apply/README.md), [backend.neyvia_updates](../backend.neyvia_updates/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/nx_promote.py](../../scripts/nx_promote.py).
