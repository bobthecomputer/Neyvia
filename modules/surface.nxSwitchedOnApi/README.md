# nxSwitchedOnApi

Re-reads on open, when the overview changes, and every 20 s while the pane is visible.

- **Public API:** `openItem`, `useSwitchedOn`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rsi.policy.switch-row`.
- **Dependencies:** [surface.nxBus](../surface.nxBus/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxSettingsApi](../surface.nxSettingsApi/README.md), [surface.nxShellLauncher](../surface.nxShellLauncher/README.md).
- **Owner:** Neyvia / nxSwitchedOnApi.
- **Files:** [web/src/neyvia/next/nxSwitchedOnApi.js](../../web/src/neyvia/next/nxSwitchedOnApi.js).
