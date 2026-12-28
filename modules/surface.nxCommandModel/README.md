# nxCommandModel

Plain-English commands in the launcher (Ctrl Space), typed or dictated: "connect OpenCode Go", "open connections", "renew my opencode go key", "sign out of claude", "dictation settings".

- **Public API:** `COMMAND_VERBS`, `CONNECTION_TARGETS`, `chatMatches`, `fold`, `nameScore`, `orderChats`, `readVerb`, `understandCommand`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-e.shell.understandCommand`.
- **Dependencies:** [surface.nxCommandContracts](../surface.nxCommandContracts/README.md), [surface.nxLauncherModel](../surface.nxLauncherModel/README.md), [surface.nxMachine](../surface.nxMachine/README.md), [surface.nxSettingsIndex](../surface.nxSettingsIndex/README.md).
- **Owner:** Neyvia / nxCommandModel.
- **Files:** [web/src/neyvia/next/nxCommandModel.js](../../web/src/neyvia/next/nxCommandModel.js).
