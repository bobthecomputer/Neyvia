# read_apart

Reads files nobody vouches for in a process of its own, with a limit on time and on memory.

- **Public API:** `ReadingStopped`, `close_readers`, `read_apart`, `serve`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/read_apart.py](../../src/grant_agent/read_apart.py).
