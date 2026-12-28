# nxDeskApi

The app screens (Unity, Roblox, Security, Decompiling) read one state per app and press real buttons: GET/POST /api/ui/desk (grant_agent.app_desks).

- **Public API:** `fileName`, `pictureUrl`, `pressDesk`, `readDesk`, `shortFolder`, `useDesk`, `useGameFolder`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxMachine](../surface.nxMachine/README.md).
- **Owner:** Neyvia / nxDeskApi.
- **Files:** [web/src/neyvia/next/nxDeskApi.js](../../web/src/neyvia/next/nxDeskApi.js).
