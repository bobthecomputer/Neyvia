# nightshift_evidence

Task-bound completion checks. Transport completion is never work evidence.

- **Public API:** `attempt_items`, `author_check`, `baseline`, `check`, `evidence_path`, `git`, `receipt_call`, `tool_receipt`, `verify_condition`.
- **Manual:** [craft.cl](../../manuals/cl/craft.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl), [workflows.cl](../../manuals/cl/workflows.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `craft.nightshift.job`, `nightshift.completion.authorable`, `nightshift.loop.contracts-evidence`, `suggest.completion.contract-carried`, `workflow.nightshift.verified-run`.
- **Dependencies:** [backend.cl.goals](../backend.cl.goals/README.md), [backend.git_look](../backend.git_look/README.md), [backend.native_access](../backend.native_access/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift_contracts](../backend.nightshift_contracts/README.md).
- **Owner:** Neyvia / craft.
- **Files:** [src/grant_agent/nightshift_evidence.py](../../src/grant_agent/nightshift_evidence.py).
