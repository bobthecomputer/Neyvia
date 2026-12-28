# jobs

Long jobs of the agent team, kept in the service so they outlive the chat that runs them.

- **Public API:** `JobStore`, `call`, `waiting_reply`, `watch`, `neyvia.job.done`, `neyvia.job.list`, `neyvia.job.progress`, `neyvia.job.start`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/jobs.py](../../src/grant_agent/connected_sessions/jobs.py).
