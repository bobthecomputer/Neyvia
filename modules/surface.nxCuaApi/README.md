# nxCuaApi

The computer-use preview's user side (plans/15-handoff.md "## T16"): POST /api/ui/cua {op, args}                       open, snapshot, input, control, allow, foreground, approve, apps, end GET  /api/ui/cua/state?sessionId=                 {

- **Public API:** `PREVIEW_OPENABLE`, `demoRequested`, `isMissing`, `opensInPreview`, `previewProgram`, `switchToDemoDriver`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxCuaFixture](../surface.nxCuaFixture/README.md), [surface.nxDocsApi](../surface.nxDocsApi/README.md), [surface.nxMachine](../surface.nxMachine/README.md).
- **Owner:** Neyvia / nxCuaApi.
- **Files:** [web/src/neyvia/next/nxCuaApi.js](../../web/src/neyvia/next/nxCuaApi.js).
