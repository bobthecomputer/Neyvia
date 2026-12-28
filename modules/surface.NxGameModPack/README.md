# NxGameModPack

Mod packaging (gamedev.mod_inspect / gamedev.mod_pack): list a project's files in the game workspace, pick the ones that make the mod, and write a new .zip with a hash manifest.

- **Public API:** `ModPackCard`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxGameFolder](../surface.NxGameFolder/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxGameDevModel](../surface.nxGameDevModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxGameModPack.
- **Files:** [web/src/neyvia/next/NxGameModPack.jsx](../../web/src/neyvia/next/NxGameModPack.jsx).
