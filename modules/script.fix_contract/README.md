# fix_contract

A bug fix becomes a contract that failed before the fix and passes after it (plan 41, idea 43).

- **Public API:** `candidates`, `main`, `run_check`, `tree`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `fix.claude-argument-named`, `fix.claude-full-access`, `fix.fuzzy-glance`, `fix.media-logout`, `fix.plan-stopping`, `fix.search-no-match`, `fix.summary-negation`, `fix.walled-root`.
- **Dependencies:** [backend.fix_checks](../backend.fix_checks/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/fix_contract.py](../../scripts/fix_contract.py).
