# NxConnections

Every account, agent and key Neyvia works with, one row each: its name, its state in a word, and a button only when there is something to press.

- **Public API:** `NxConnections`.
- **Manual:** [connections.cl](../../manuals/cl/connections.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `conn.keys.every-provider`.
- **Dependencies:** [surface.NxConnectionCard](../surface.NxConnectionCard/README.md), [surface.NxConnectionSignin](../surface.NxConnectionSignin/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxPaneLoading](../surface.NxPaneLoading/README.md), [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.ProviderMark](../surface.ProviderMark/README.md), [surface.nxAnnounce](../surface.nxAnnounce/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxConnectionsModel](../surface.nxConnectionsModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxServiceFetch](../surface.nxServiceFetch/README.md), [surface.nxWebLinks](../surface.nxWebLinks/README.md).
- **Owner:** Neyvia / NxConnections.
- **Files:** [web/src/neyvia/next/NxConnections.jsx](../../web/src/neyvia/next/NxConnections.jsx).

# nxConnections

Connections on the settings rows: what a row says when it opens.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxConnections.css](../../web/src/neyvia/next/nxConnections.css).
