# nxSunModel

The one time-of-day source for the themes (plan 29 THEMES2): where the sun is, which part of the day it is, and what "Follow the sun" shows.

- **Public API:** `BLEND_MINUTES`, `BLEND_TARGET`, `INKS`, `PALETTE_VARS`, `SURFACES`, `blendVars`, `dayPartAt`, `daylightAt`, `followedTheme`, `horizonAt`, `inkOn`, `lampPaletteOf`, `meetingColor`, `minutesOfDay`, `mixHex`, `mixPalettes`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxLookModel](../surface.nxLookModel/README.md), [surface.nxThemeRegistry](../surface.nxThemeRegistry/README.md).
- **Owner:** Neyvia / nxSunModel.
- **Files:** [web/src/neyvia/next/nxSunModel.js](../../web/src/neyvia/next/nxSunModel.js).
