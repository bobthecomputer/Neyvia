# live_check

After every switch, check the live install.

- **Public API:** `Api`, `Unreachable`, `check_bell`, `check_chat`, `check_health`, `check_self_check`, `check_stale`, `check_voice`, `data`, `main`, `needs_sign_in`, `needs_you`, `parse_time`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `selfcheck.unfinished-is-partial`, `verify.live.readers`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/live_check.py](../../scripts/live_check.py).
