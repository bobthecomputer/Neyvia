# proofs-e-chat

Explicit proof fixture port selection (int3_ports.py).

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `activity.duration`, `activity.href`, `chat.sibling-keys`, `chat.stopped-body`, `chat.stopped-visibility`, `proofs-e.chat.activity`, `proofs-e.chat.chip`, `proofs-e.chat.commandSummary`, `proofs-e.chat.desktop-stream`, `proofs-e.chat.diff`, `proofs-e.chat.family`, `proofs-e.chat.normalizedCalls`, `proofs-e.chat.phase`, `proofs-e.chat.pollDelivery`, `proofs-e.chat.presentation`, `proofs-e.chat.safe-display`, `proofs-e.chat.streamState`, `proofs-e.chat.streamTransition`, `proofs-e.chat.stringField`, `proofs-e.chat.surfaces`, `proofs-e.chat.trace`, `proofs-e.chat.utf16`, `proofs-e.chat.visibleActivity`, `recovery.decision`, `recovery.interrupted`, `recovery.merge`, `recovery.quiet`, `recovery.recorded`, `recovery.unowned`.
- **Dependencies:** [script.sibling_keys](../script.sibling_keys/README.md), [surface.neyviaChatContracts](../surface.neyviaChatContracts/README.md), [surface.neyviaChatStream](../surface.neyviaChatStream/README.md), [surface.neyviaFrontendContracts](../surface.neyviaFrontendContracts/README.md), [surface.neyviaRunActivity](../surface.neyviaRunActivity/README.md), [surface.neyviaToolCallPresentation](../surface.neyviaToolCallPresentation/README.md), [surface.neyviaToolVisuals](../surface.neyviaToolVisuals/README.md), [surface.workspaceModel](../surface.workspaceModel/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/proofs-e-chat.mjs](../../scripts/proofs-e-chat.mjs).
