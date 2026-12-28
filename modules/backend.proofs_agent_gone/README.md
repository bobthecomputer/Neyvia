# proofs_agent_gone

Agent-gone contract (connected_sessions/broker.py _reap_agentless): a turn whose agent process exited never stays running.

- **Public API:** `require`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `connected.run.agent-gone`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.chat_stream](../backend.chat_stream/README.md), [backend.connected_sessions.__init__](../backend.connected_sessions.__init__/README.md), [backend.connected_sessions.broker](../backend.connected_sessions.broker/README.md), [backend.connected_sessions.neyvia](../backend.connected_sessions.neyvia/README.md), [backend.connected_sessions.runs](../backend.connected_sessions.runs/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.neyvia_conversations](../backend.neyvia_conversations/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_agent_gone.py](../../src/grant_agent/proofs_agent_gone.py).
