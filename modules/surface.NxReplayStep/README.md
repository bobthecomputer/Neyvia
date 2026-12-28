# NxReplayStep

Step through what an agent did (idea 58): one action at a time — commands, edits with their recorded diff, errors, questions, screen actions — each with the recorded picture that belongs to it (nxReplayStepModel: exact, labelled approximate

- **Public API:** `NxReplayStep`.
- **Manual:** [mission-timeline.cl](../../manuals/cl/mission-timeline.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `track.replay-pictures`.
- **Dependencies:** [surface.NxDisclosure](../surface.NxDisclosure/README.md), [surface.NxServiceImg](../surface.NxServiceImg/README.md), [surface.agentview.nxAgentViewApi](../surface.agentview.nxAgentViewApi/README.md), [surface.nxChangesApi](../surface.nxChangesApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md), [surface.nxReplayStepModel](../surface.nxReplayStepModel/README.md).
- **Owner:** Neyvia / NxReplayStep.
- **Files:** [web/src/neyvia/next/NxReplayStep.jsx](../../web/src/neyvia/next/NxReplayStep.jsx).
