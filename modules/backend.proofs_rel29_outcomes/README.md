# proofs_rel29_outcomes

Release-29 owner outcomes on disposable local state; no provider calls.

- **Public API:** `agents`, `autopilot`, `comments`, `film_presentation`, `film_usage`, `memory`, `refused`, `running_now`, `running_routines`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `agents.live-overview`, `agents.running-now`, `agents.running-routines`, `autopilot.live-manual-selection`, `comments.append-only`, `comments.send`, `efficiency.laya-zero-savings`, `memory.launcher-host-binding`, `nightshift.claude-session-usage`, `transparency.helper-reports`, `transparency.quiet-unreported`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.agents_overview](../backend.agents_overview/README.md), [backend.connected_sessions.claude_transcript](../backend.connected_sessions.claude_transcript/README.md), [backend.connected_sessions.claude_usage](../backend.connected_sessions.claude_usage/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.cue_memory](../backend.cue_memory/README.md), [backend.neyvia_autopilot](../backend.neyvia_autopilot/README.md), [backend.neyvia_comments](../backend.neyvia_comments/README.md), [backend.neyvia_memory_tools](../backend.neyvia_memory_tools/README.md), [backend.neyvia_nightshift](../backend.neyvia_nightshift/README.md), [backend.neyvia_time_tools](../backend.neyvia_time_tools/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_ledger](../backend.nightshift_ledger/README.md), [backend.proofs_local_session_fixture](../backend.proofs_local_session_fixture/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_rel29_outcomes.py](../../src/grant_agent/proofs_rel29_outcomes.py).
