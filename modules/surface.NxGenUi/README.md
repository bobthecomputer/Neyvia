# NxGenUi

What the message around a block knows: its chat (for Send) and whether it is still arriving.

- **Public API:** `GenButton`, `GenChips`, `GenSelect`, `GenUiContext`, `NxGenUi`, `phoneFold`.
- **Manual:** [cards.cl](../../manuals/cl/cards.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxAnswerRow](../surface.NxAnswerRow/README.md), [surface.NxAtlasBrief](../surface.NxAtlasBrief/README.md), [surface.NxLaunchCard](../surface.NxLaunchCard/README.md), [surface.NxMedia](../surface.NxMedia/README.md), [surface.NxPageAddress](../surface.NxPageAddress/README.md), [surface.NxRecap](../surface.NxRecap/README.md), [surface.NxServiceImg](../surface.NxServiceImg/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxDocsApi](../surface.nxDocsApi/README.md), [surface.nxErrorModel](../surface.nxErrorModel/README.md), [surface.nxGenUi](../surface.NxGenUi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxQuestionContext](../surface.nxQuestionContext/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md).
- **Owner:** Neyvia / NxGenUi.
- **Files:** [web/src/neyvia/next/NxGenUi.jsx](../../web/src/neyvia/next/NxGenUi.jsx).

# nxGenUi

Intelligent UI blocks inside a reply (NxGenUi): a quiet card of Neyvia's own controls.

- **Public API:** `CATALOG`, `FUNCTIONS`, `GENUI_LANG`, `INPUT_TYPES`, `cardId`, `choiceLabel`, `defaultFor`, `display`, `drawable`, `evaluate`, `fallbackText`, `formatNumber`, `inputsOf`, `interpolate`, `isOpen`, `normalizeOptions`, `optionsOf`, `parseLoose`, `readBlock`, `resolveValue`, `rowsOf`, `scopeFor`, `sendLabel`, `sendMessageFor`, `sendToChat`, `sendToChatAndWait`, `statsOf`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.send.lifecycle-settles`, `chat.send.memory-refusal-shown`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nxGenUi.
- **Files:** [web/src/neyvia/next/nxGenUi.css](../../web/src/neyvia/next/nxGenUi.css), [web/src/neyvia/next/nxGenUi.js](../../web/src/neyvia/next/nxGenUi.js).
