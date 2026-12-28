# NxTrustedFolders

The folders the owner trusts once (neyvia_trusted_folders_command: {} reads, {action: "add"|"remove", path} changes; only the owner in the app may change it).

- **Public API:** `TrustedFoldersSetting`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxFolderPicker](../surface.NxFolderPicker/README.md), [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxTrustedFolders.
- **Files:** [web/src/neyvia/next/NxTrustedFolders.jsx](../../web/src/neyvia/next/NxTrustedFolders.jsx).
