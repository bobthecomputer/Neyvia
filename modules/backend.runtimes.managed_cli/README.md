# managed_cli

Compatibility adapter that supervises an installed, user-owned agent harness.

- **Public API:** `ClaudeCodeRuntimeAdapter`, `DeepSeekHarnessRuntimeAdapter`, `GptmeRuntimeAdapter`, `GrokBuildRuntimeAdapter`, `KimiCodeRuntimeAdapter`, `ManagedCliRuntimeAdapter`, `ManagedCliSpec`, `PiRuntimeAdapter`, `PrimeAgentRuntimeAdapter`, `RookRuntimeAdapter`, `WallbreakerRuntimeAdapter`, `normalize_managed_cli_model`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-b.harness.model-policy`.
- **Dependencies:** [backend.models](../backend.models/README.md), [backend.runtimes.base](../backend.runtimes.base/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtimes/managed_cli.py](../../src/grant_agent/runtimes/managed_cli.py).
