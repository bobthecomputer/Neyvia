# collect_dependency_license_evidence

Record which licence every dependency of the Windows release declares, from exactly the packages the lock files name.

- **Public API:** `cargo_evidence`, `collect`, `main`, `python_evidence`, `shipped_requirements`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.dependency_inventory](../backend.dependency_inventory/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/collect_dependency_license_evidence.py](../../scripts/collect_dependency_license_evidence.py).
