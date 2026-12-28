# managed_environment

Build, repair and fill Neyvia's private Python environment, one set-up at a time.

- **Public API:** `NeedsOtherPython`, `SetupError`, `forget_unfinished_packages`, `give_pip`, `has_pip`, `main`, `prepare`, `run`, `setup_lock`, `venv_python`, `wrote_nothing`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/managed_environment.py](../../src/grant_agent/managed_environment.py).
