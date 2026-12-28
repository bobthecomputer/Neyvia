# walled_service

Start, stop and prove walled workers: their own state folder, port and a stripped environment.

- **Public API:** `main`, `probe`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.worker.wall`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/walled_service.py](../../scripts/walled_service.py).
