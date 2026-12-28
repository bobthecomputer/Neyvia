# python_kernel

The ``python.kernel`` native tool: a persistent Python kernel per chat session (after Prime Agent).

- **Public API:** `KernelClient`, `handler`, `host_requests`, `service_post`, `status_handler`, `status_tool_spec`, `tool_spec`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [tools-depth.cl](../../manuals/cl/tools-depth.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manual-checks.tools-depth.python-kernel-session`, `tools-depth.python-kernel`.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.connected_sessions.forward](../backend.connected_sessions.forward/README.md), [backend.fading_memory](../backend.fading_memory/README.md), [backend.process_tree](../backend.process_tree/README.md), [backend.provider_state_io](../backend.provider_state_io/README.md), [backend.saved_keys](../backend.saved_keys/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / tools-depth.
- **Files:** [src/grant_agent/python_kernel.py](../../src/grant_agent/python_kernel.py).
