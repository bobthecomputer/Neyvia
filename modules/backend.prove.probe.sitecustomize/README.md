# sitecustomize

Runs inside the checked program's own Python, before its code (neyvia.prove puts this folder first on PYTHONPATH).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/prove/probe/sitecustomize.py](../../src/grant_agent/prove/probe/sitecustomize.py).
