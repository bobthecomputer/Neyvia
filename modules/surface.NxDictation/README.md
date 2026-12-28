# NxDictation

The box being spoken into closed, or has nowhere to show an offer: say where the words are, unless a box now on screen offers them.

- **Public API:** `AnyFieldDictation`, `DictationGhost`, `DictationStrip`, `MicButton`, `startDictationIn`, `useDictation`, `useTextareaDictation`.
- **Manual:** [dictation.cl](../../manuals/cl/dictation.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.details.nxDetails](../surface.details.nxDetails/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxDictation](../surface.NxDictation/README.md), [surface.nxDictationEdit](../surface.nxDictationEdit/README.md), [surface.nxDictationEngine](../surface.nxDictationEngine/README.md), [surface.nxDictationReveal](../surface.nxDictationReveal/README.md), [surface.nxDictationShortcut](../surface.nxDictationShortcut/README.md), [surface.nxDictationVault](../surface.nxDictationVault/README.md), [surface.nxMachine](../surface.nxMachine/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxSpeechSetup](../surface.nxSpeechSetup/README.md).
- **Owner:** Neyvia / NxDictation.
- **Files:** [web/src/neyvia/next/NxDictation.jsx](../../web/src/neyvia/next/NxDictation.jsx).

# nxDictation

Dictation: mic button, live strip (waveform + words so far), notes.

- **Public API:** `BROWSER_LOCAL_ONLY`, `RATE`, `dictationNames`, `micMessage`, `prepareAudio`, `processSpoken`, `redecodeDictation`, `releaseMicNow`, `startBrowserDictation`, `startDictation`.
- **Manual:** [dictation.cl](../../manuals/cl/dictation.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `dictation.capture.cancel-pending`.
- **Dependencies:** [surface.neyviaDictation](../surface.neyviaDictation/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxDictationEdit](../surface.nxDictationEdit/README.md), [surface.nxDictationParts](../surface.nxDictationParts/README.md), [surface.nxDictationVault](../surface.nxDictationVault/README.md), [surface.nxFollowMic](../surface.nxFollowMic/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md).
- **Owner:** Neyvia / nxDictation.
- **Files:** [web/src/neyvia/next/nxDictation.css](../../web/src/neyvia/next/nxDictation.css), [web/src/neyvia/next/nxDictation.js](../../web/src/neyvia/next/nxDictation.js).
