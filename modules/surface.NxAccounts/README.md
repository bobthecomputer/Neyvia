# NxAccounts

Runs one change; resolves with the new data, and keeps the screen current.

- **Public API:** `AccountGroup`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `accounts.signins.bounded`.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxAccountsModel](../surface.nxAccountsModel/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxOwner](../surface.nxOwner/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxAccounts.
- **Files:** [web/src/neyvia/next/NxAccounts.jsx](../../web/src/neyvia/next/NxAccounts.jsx).

# nxAccounts

Settings > Account: what the row kit does not have, the password field and its strength.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `settings.pending-service`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxAccounts.css](../../web/src/neyvia/next/nxAccounts.css).
