# NxOnboardingPacks

Add-on packs in setup: each one installs on its own through onboarding_pack_install_command (the same call as neyvia.onboarding.pack), shows its progress while the copy runs, and says Installed once every file passed its checksum.

- **Public API:** `Meter`, `PackRow`, `PacksSection`, `usePackStatus`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxPage](../surface.NxPage/README.md), [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxOnboardingModel](../surface.nxOnboardingModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxOnboardingPacks.
- **Files:** [web/src/neyvia/next/NxOnboardingPacks.jsx](../../web/src/neyvia/next/NxOnboardingPacks.jsx).
