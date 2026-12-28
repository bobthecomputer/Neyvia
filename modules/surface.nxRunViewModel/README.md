# nxRunViewModel

The chat screen's view of a run (connected_session_run_view_command): every sub-agent of any harness, the images the chat and its sub-agents made or looked at, the newest viewable output, and LAYA use.

- **Public API:** `FRESH_MS`, `LANES`, `OBSERVATION_MS`, `actionWords`, `agentImages`, `ago`, `assetAttachment`, `assetSource`, `assetsByItem`, `boardLanes`, `cardRow`, `clockTime`, `endedWords`, `folderName`, `headline`, `imageSources`, `intentWords`, `layaState`, `layaUse`, `liveNow`, `mapPlace`, `mapRange`, `moveCard`, `nudgeCard`, `observationState`, `observedView`, `plainWords`, `previewShown`, `progressOf`, `removable`, `rosterRows`, `rosterWords`, `stillMoving`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.run.attribution`, `chat.run.board`, `chat.run.coverage`, `chat.run.frame-version`, `chat.run.freshness`, `chat.run.http-output`, `chat.run.laya`, `chat.run.laya-truth`, `chat.run.lifecycle`, `chat.run.live`, `chat.run.now-tip`, `chat.run.preview`, `chat.run.rendered`, `chat.run.roster`.
- **Dependencies:** [surface.nxCommandText](../surface.nxCommandText/README.md), [surface.nxSummarySignals](../surface.nxSummarySignals/README.md).
- **Owner:** Neyvia / nxRunViewModel.
- **Files:** [web/src/neyvia/next/nxRunViewModel.js](../../web/src/neyvia/next/nxRunViewModel.js).
