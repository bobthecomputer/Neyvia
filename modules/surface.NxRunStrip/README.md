# NxRunStrip

What the chat is doing lives once, as the live line at the end of the thread (NxThread).

- **Public API:** `NxRunStrip`.
- **Manual:** [agents.cl](../../manuals/cl/agents.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `capacity.broker-same-session`, `capacity.total-budget`, `chat.stop-queued-steer`, `chat.voice.no-internal-labels`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxRunProgress](../surface.NxRunProgress/README.md), [surface.nxErrorModel](../surface.nxErrorModel/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxRunViewApi](../surface.nxRunViewApi/README.md), [surface.nxRunViewModel](../surface.nxRunViewModel/README.md), [surface.nxStore](../surface.nxStore/README.md).
- **Owner:** Neyvia / NxRunStrip.
- **Files:** [web/src/neyvia/next/NxRunStrip.jsx](../../web/src/neyvia/next/NxRunStrip.jsx).

# nxRunStrip

Styles nxRunStrip with Neyvia's shared theme tokens.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxRunStrip.css](../../web/src/neyvia/next/nxRunStrip.css).
