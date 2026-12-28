# base

A Linux command line for WSL's bash, handed over as it is. Without --exec, wsl.exe first gives its whole line to the

- **Public API:** `AgentRuntimeAdapter`, `build_mission_resume_objective`, `mission_cycle_phase`, `mission_executor_route`, `mission_phase_route`, `neyvia_managed_runtime_root`, `opencode_data_home`, `opencode_stores`, `route_role_for_phase`, `runtime_bin_candidates`, `runtime_lookup_path`, `runtime_subprocess_env`, `runtime_which`, `shell_join`, `shell_with_runtime_path`, `shutil_which`, `wsl_argv`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-b.harness.catalog`.
- **Dependencies:** [backend.cli_user_config](../backend.cli_user_config/README.md), [backend.models](../backend.models/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md), [backend.ultra_reasoning](../backend.ultra_reasoning/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtimes/base.py](../../src/grant_agent/runtimes/base.py).
