# nxTransparencyModel

Provider-independent presentation of the canonical connected-session items.

- **Public API:** `FELT_MARK`, `TRANSPARENCY_CHOICES`, `TRANSPARENCY_LEVELS`, `detailExpanded`, `detailText`, `diffText`, `itemVisible`, `keptToItself`, `normalizeTransparency`, `reasoningNotice`, `stripAnsi`, `toolDetails`, `toolFailed`, `toolMetadata`, `toolSucceeded`, `transparencyChoice`, `visibleTranscriptItems`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [transparency.cl](../../manuals/cl/transparency.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.continuation.quiet-reasons`, `chat.fix.exit-not-reported`, `chat.host-packet-titles`, `transparency.details`, `transparency.expanded`, `transparency.metadata`, `transparency.normalize`, `transparency.notice`, `transparency.patch`, `transparency.quiet-unreported`, `transparency.text`, `transparency.visible`.
- **Dependencies:** [surface.neyviaPresentationContracts](../surface.neyviaPresentationContracts/README.md), [surface.nxChatPresentation](../surface.nxChatPresentation/README.md), [surface.nxModelLabel](../surface.nxModelLabel/README.md), [surface.nxNeedsModel](../surface.nxNeedsModel/README.md).
- **Owner:** Neyvia / nxTransparencyModel.
- **Files:** [web/src/neyvia/next/nxTransparencyModel.js](../../web/src/neyvia/next/nxTransparencyModel.js).
