# process_tree

Who is whose parent, for every process on the PC, from one OS snapshot.

- **Public API:** `ancestors`, `is_zombie`, `light_pairs`, `parent_map`, `quicken_psutil`, `runs_under`, `stop_tree`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.chat_run_control](../backend.chat_run_control/README.md), [backend.contract_resources](../backend.contract_resources/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/process_tree.py](../../src/grant_agent/process_tree.py).
