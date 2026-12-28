# browser_retention

What the browser keeps of the pages an agent worked on, and for how long.

- **Public API:** `decide`, `drive_receipt`, `forget_work`, `keep_answer`, `private_answer`, `site`, `task_folder`, `task_receipt`, `tidy`, `tidy_soon`, `trim`, `trim_tasks`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.laya_client.contracts](../backend.laya_client.contracts/README.md), [backend.laya_ledger](../backend.laya_ledger/README.md), [backend.laya_service](../backend.laya_service/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/browser_retention.py](../../src/grant_agent/browser_retention.py).
