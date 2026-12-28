# runtime_memory

Opt-in, local-only allocation samples. Receipts contain locations and sizes, never object values.

- **Public API:** `start`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `runtime.memory-retention`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/runtime_memory.py](../../src/grant_agent/runtime_memory.py).
