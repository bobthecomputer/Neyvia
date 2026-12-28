# program_tools

Provider-independent program calls through the caller's existing gateway.

- **Public API:** `journey`, `journey_spec`, `journey_status`, `journey_status_spec`, `read_receipt`, `retain_authored`, `rollback_authored`, `run`, `sdk_tool`, `tool_spec`, `versioned_catalog`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c7.authored-tools-pinned`, `c7.journey-fresh-answer-capture`.
- **Dependencies:** [backend.agent_questions](../backend.agent_questions/README.md), [backend.capability_contracts](../backend.capability_contracts/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.durability](../backend.durability/README.md), [backend.harness_jobs](../backend.harness_jobs/README.md), [backend.manual_versions](../backend.manual_versions/README.md), [backend.model_view](../backend.model_view/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.program_worker](../backend.program_worker/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_doors](../backend.tool_doors/README.md), [backend.tool_factory](../backend.tool_factory/README.md), [backend.tool_intent](../backend.tool_intent/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/program_tools.py](../../src/grant_agent/program_tools.py).
