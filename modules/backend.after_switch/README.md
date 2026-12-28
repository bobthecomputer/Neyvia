# after_switch

The check after every switch: scripts/live_check.py run against the service that was just switched, in plain words.

- **Public API:** `check`, `enabled`, `follow`, `follow_wanted`, `root_of`, `self_check_running`, `start_follow`, `summarize`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `switch.after-check-follow`, `switch.after-check-words`.
- **Dependencies:** [backend.local_caller](../backend.local_caller/README.md), [backend.local_pages](../backend.local_pages/README.md), [backend.neyvia_apply](../backend.neyvia_apply/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/after_switch.py](../../src/grant_agent/after_switch.py).
