# nxProjectPreviewModel

The project preview's pure rules (no imports, run by the project-preview contract under node): which addresses are previewed, the feel choices, how a picked element's source is worded ("exact" only from the compiler) and what changed on it

- **Public API:** `CONTRAST_OPTIONS`, `DEFAULT_FEEL`, `DENSITY_OPTIONS`, `MOTION_OPTIONS`, `elementDiff`, `isLocalDevServer`, `sameFeel`, `sourceLine`.
- **Manual:** [browser.cl](../../manuals/cl/browser.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `preview.point.honest-location`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxProjectPreviewModel.
- **Files:** [web/src/neyvia/next/nxProjectPreviewModel.js](../../web/src/neyvia/next/nxProjectPreviewModel.js).
