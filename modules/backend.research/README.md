# research

Path.glob semantics: only ** crosses directories; **/ can be empty.

- **Public API:** `SearchMatch`, `search_workspace`, `search_workspace_bounded`, `search_workspace_detailed`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `d-ui.search-bounds`, `native.search-bounded`, `p22.research-workspace-search`, `research.manual.checks-observe-goal`.
- **Dependencies:** [backend.local_network_policy](../backend.local_network_policy/README.md), [backend.proofs_d_ui_planning](../backend.proofs_d_ui_planning/README.md), [backend.subprocess_utils](../backend.subprocess_utils/README.md), [backend.text_encoding](../backend.text_encoding/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/research.py](../../src/grant_agent/research.py).
