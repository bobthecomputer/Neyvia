# kernel_repl

Neyvia's persistent Python kernel process (after Prime Agent's REPL; no Jupyter).

- **Public API:** `Kernel`, `interrupt`, `main`, `serve`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [tools-depth.cl](../../manuals/cl/tools-depth.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `tools-depth.python-kernel`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.tool_discovery](../backend.tool_discovery/README.md).
- **Owner:** Neyvia / tools-depth.
- **Files:** [src/grant_agent/kernel_repl.py](../../src/grant_agent/kernel_repl.py).
