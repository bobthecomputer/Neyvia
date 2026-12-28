# NxVoice

Voice control (plan 15 T3): hold Ctrl+Alt+Space (or press the Voice button in the strip), say a command, release.

- **Public API:** `KEYMAP`, `NxKeysHelp`, `NxVoice`, `VoiceButton`, `startVoiceCommand`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxAnnounce](../surface.nxAnnounce/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxCommandHandoff](../surface.nxCommandHandoff/README.md), [surface.nxCommandModel](../surface.nxCommandModel/README.md), [surface.nxDictation](../surface.NxDictation/README.md), [surface.nxDictationEngine](../surface.nxDictationEngine/README.md), [surface.nxDictationShortcut](../surface.nxDictationShortcut/README.md), [surface.nxErrorModel](../surface.nxErrorModel/README.md), [surface.nxMachine](../surface.nxMachine/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxVoice](../surface.NxVoice/README.md).
- **Owner:** Neyvia / NxVoice.
- **Files:** [web/src/neyvia/next/NxVoice.jsx](../../web/src/neyvia/next/NxVoice.jsx).

# nxVoice

Voice control card (above the strip) and the "Keyboard and voice" sheet.

- **Public API:** `VOICE_GRAMMAR`, `isVoiceUnavailable`, `loadVoiceCommands`, `voiceContext`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.nxApi](../surface.nxApi/README.md), [surface.nxBus](../surface.nxBus/README.md), [surface.nxOsStore](../surface.nxOsStore/README.md).
- **Owner:** Neyvia / nxVoice.
- **Files:** [web/src/neyvia/next/nxVoice.css](../../web/src/neyvia/next/nxVoice.css), [web/src/neyvia/next/nxVoice.js](../../web/src/neyvia/next/nxVoice.js).
