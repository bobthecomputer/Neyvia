# NxAgentStarts

The owner's switch for agents starting sessions, one per app (neyvia_agent_starts_command: {} reads, {app, choice} sets; only the owner in the app may set it).

- **Public API:** `AgentStartsSetting`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.nxApi](../surface.nxApi/README.md).
- **Owner:** Neyvia / NxAgentStarts.
- **Files:** [web/src/neyvia/next/NxAgentStarts.jsx](../../web/src/neyvia/next/NxAgentStarts.jsx).
