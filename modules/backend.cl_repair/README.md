# cl_repair

Quiet repair for Neyvia tool calls (plan 40 idea 27): a call that cannot run as sent, for a known reason, is fixed and

- **Public API:** `cl_arguments`, `describe_arguments`, `enabled`, `needs_action_id`, `note`, `record`, `recovery_call`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `harness.quiet-repair`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/cl_repair.py](../../src/grant_agent/cl_repair.py).
