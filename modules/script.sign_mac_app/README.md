# sign_mac_app

Sign a Mac app that carries programs of its own, and have Apple check it (notarisation) when asked to.

- **Public API:** `isDeveloperId`, `isMachO`, `notarize`, `notaryLogin`, `signApp`, `signInside`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/sign_mac_app.mjs](../../scripts/sign_mac_app.mjs).
