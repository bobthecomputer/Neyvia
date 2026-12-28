# apply_change

Apply update for one change: a branch, some commits or a few files, laid over the RUNNING release and nothing else.

- **Public API:** `Refused`, `Running`, `build`, `check`, `freeze`, `home_of`, `in_release`, `keep_screens`, `lay`, `made_by_hand`, `missing_names`, `plan`, `prepare`, `read_code`, `running_only`, `screen_imports`, `stop_if_running_only`, `words`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `update.apply.keeps-running-code`, `update.ship.one-change`, `update.ship.refuses`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.module_facts](../backend.module_facts/README.md), [backend.module_map](../backend.module_map/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/apply_change.py](../../src/grant_agent/apply_change.py).
