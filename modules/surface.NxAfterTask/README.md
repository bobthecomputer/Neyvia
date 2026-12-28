# NxAfterTask

Whether agents improve a task once it works, and how much of each plan they leave alone (neyvia_after_task_command: {} reads, {action: "set", level|reserve} changes; only the owner in the app may change it).

- **Public API:** `AfterTaskSettings`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [surface.NxSettingsKit](../surface.NxSettingsKit/README.md), [surface.nxApi](../surface.nxApi/README.md), [surface.nxPrimitives](../surface.nxPrimitives/README.md).
- **Owner:** Neyvia / NxAfterTask.
- **Files:** [web/src/neyvia/next/NxAfterTask.jsx](../../web/src/neyvia/next/NxAfterTask.jsx).
