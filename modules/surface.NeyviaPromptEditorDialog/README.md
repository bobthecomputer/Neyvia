# NeyviaPromptEditorDialog

Every rule starts with .nx: the shared reset (nxTokens.css, .nx button and .nx textarea) has the weight of one class more than a bare name and loads later, so without it the text box and the buttons lose their size, padding and border.

- **Public API:** `NeyviaPromptEditorDialog`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [system-prompts.cl](../../manuals/cl/system-prompts.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `prompts.entry.one-click`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.nxBus](../surface.nxBus/README.md), [surface.promptFileImport](../surface.promptFileImport/README.md).
- **Owner:** Neyvia / NeyviaPromptEditorDialog.
- **Files:** [web/src/neyvia/NeyviaPromptEditorDialog.css](../../web/src/neyvia/NeyviaPromptEditorDialog.css), [web/src/neyvia/NeyviaPromptEditorDialog.jsx](../../web/src/neyvia/NeyviaPromptEditorDialog.jsx).
