# nxComposerModel

Pure rules behind the composer's + menu: image limits, which route can take images, the retry identity of a send, and how a Neyvia tool is labelled.

- **Public API:** `IMAGE_TYPES`, `MAX_FILES`, `MAX_FILES_TOTAL_BYTES`, `MAX_FILE_BYTES`, `MAX_IMAGES`, `MAX_IMAGES_TOTAL_CHARS`, `MAX_IMAGE_CHARS`, `admitFiles`, `admitImages`, `argumentSkeleton`, `base64Chars`, `boxQuestion`, `createDraftStore`, `filterTools`, `imageBlocker`, `isUiTool`, `parseArguments`, `planImageReads`, `protectAttachmentDrafts`, `sendIdentity`, `stripDataUrl`, `toolMutates`, `toolScope`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `composer.admitFiles`, `composer.admitImages`, `composer.argumentSkeleton`, `composer.attachResult`, `composer.base64Chars`, `composer.draftUpdate`, `composer.filterTools`, `composer.imageBlocker`, `composer.parseArguments`, `composer.planImageReads`, `composer.sendIdentity`, `composer.stripDataUrl`, `composer.toolMutates`, `composer.toolScope`.
- **Dependencies:** [surface.nxProofsEContracts](../surface.nxProofsEContracts/README.md).
- **Owner:** Neyvia / nxComposerModel.
- **Files:** [web/src/neyvia/next/nxComposerModel.js](../../web/src/neyvia/next/nxComposerModel.js).
