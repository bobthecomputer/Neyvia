# publish_desktop_update

Make the three files of a Windows release: the installer, its signature, and the list installed apps read (latest.json).

- **Public API:** `build`, `check_key`, `main`, `release_files`, `sign`, `signature_problem`, `signing_env`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/publish_desktop_update.py](../../scripts/publish_desktop_update.py).
