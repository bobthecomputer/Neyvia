# NxLook

The look's own settings: text size (Basics), background, typeface and following the sun (Fonts and background).

- **Public API:** `BackgroundSetting`, `LookControls`, `SunSetting`, `TextSizeSetting`, `TypefaceSetting`, `useLookSaver`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.nxLookApi](../surface.nxLookApi/README.md), [surface.nxLookModel](../surface.nxLookModel/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxSettingsApi](../surface.nxSettingsApi/README.md), [surface.nxSpring](../surface.nxSpring/README.md), [surface.nxThemeRegistry](../surface.nxThemeRegistry/README.md).
- **Owner:** Neyvia / NxLook.
- **Files:** [web/src/neyvia/next/NxLook.jsx](../../web/src/neyvia/next/NxLook.jsx).

# nxLook

Settings > Look on the shell root (NxShell sets the attributes from nxLookModel.js): the typeface pair, the text size and, when it isn't the theme's own, the background behind the chats with its dim layer.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxLook.css](../../web/src/neyvia/next/nxLook.css).
