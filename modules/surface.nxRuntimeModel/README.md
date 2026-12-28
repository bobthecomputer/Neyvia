# nxRuntimeModel

The Runtime page's rows: the harness catalog (get_harness_catalog_command: found, version, readiness, sign-in) joined with the live matrix (GET /api/ui/runtime: connected adapter, what it can do, models, owner ceilings).

- **Public API:** `CEILINGS`, `POLICY_APPS`, `mergeRuntimes`, `runtimeSummary`.
- **Manual:** [connections.cl](../../manuals/cl/connections.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [settings.cl](../../manuals/cl/settings.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.claude.one-sign-in`, `runtime.mergeRuntimes`, `runtime.runtimeSummary`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxRuntimeModel.
- **Files:** [web/src/neyvia/next/nxRuntimeModel.js](../../web/src/neyvia/next/nxRuntimeModel.js).
