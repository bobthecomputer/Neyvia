# crashproof

Durable N-E-Y-V-I-A task coordination without model-driven polling.

- **Public API:** `CrashProofStore`, `utc_now_iso`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `a-cli.crash.autonomy`, `a-cli.crash.claim`, `a-cli.crash.recover`, `a-cli.crash.result`, `a-cli.crash.submit`, `a-cli.crash.summary`, `a-cli.crash.time`, `a-cli.crash.transition`.
- **Dependencies:** [backend.neyvia_conversations](../backend.neyvia_conversations/README.md), [backend.proofs_a_cli](../backend.proofs_a_cli/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/crashproof.py](../../src/grant_agent/crashproof.py).
