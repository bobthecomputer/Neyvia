# NxPlayPanel

"Play this build" in the "This chat" panel (src/grant_agent/playable_build.py).

- **Public API:** `NxPlayPanel`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.play.behavior`, `chat.play.behavior-rejection`, `chat.play.check-types`, `chat.play.receipt`, `chat.play.run`.
- **Dependencies:** [surface.NxErrorNotice](../surface.NxErrorNotice/README.md), [surface.NxLiveControl](../surface.NxLiveControl/README.md), [surface.NxMedia](../surface.NxMedia/README.md), [surface.NxPlaySurface](../surface.NxPlaySurface/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxPlayPanel.
- **Files:** [web/src/neyvia/next/NxPlayPanel.jsx](../../web/src/neyvia/next/NxPlayPanel.jsx).

# nxPlayPanel

"Play this build" (NxPlayPanel.jsx): one card in the "This chat" panel, the same family as the crew card.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxPlayPanel.css](../../web/src/neyvia/next/nxPlayPanel.css).
