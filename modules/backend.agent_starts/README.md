# agent_starts

The owner's switch for each app: "Agents may start sessions: ask each time / always".

- **Public API:** `always`, `ask_paid`, `calling_app`, `card_verdict`, `choices`, `command`, `paid_words`, `standing_yes`, `start_call`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `packs.start.switch`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_sharing](../backend.chat_sharing/README.md), [backend.connected_sessions.neyvia_options](../backend.connected_sessions.neyvia_options/README.md), [backend.connected_sessions.program_rights](../backend.connected_sessions.program_rights/README.md), [backend.neyvia_agentview](../backend.neyvia_agentview/README.md), [backend.owner_trust](../backend.owner_trust/README.md), [backend.tool_doors](../backend.tool_doors/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/agent_starts.py](../../src/grant_agent/agent_starts.py).
