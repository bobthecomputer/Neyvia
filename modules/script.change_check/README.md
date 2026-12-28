# change_check

Check a change by itself: fast checks first, slow ones only where it touched, one plain line at the end.

- **Public API:** `main`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `checks.fast-first`, `checks.visual-frozen-data`, `checks.visual-recheck`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/change_check.py](../../scripts/change_check.py).
