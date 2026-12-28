# neyvia_nightshift

User, bot and desktop access to the existing durable Night Shift engine.

- **Public API:** `call`, `for_program`, `handle_command`, `is_the_persons`, `request`, `respond`, `neyvia.nightshift.begin`, `neyvia.nightshift.block`, `neyvia.nightshift.colleagues`, `neyvia.nightshift.create`, `neyvia.nightshift.edit`, `neyvia.nightshift.import`, `neyvia.nightshift.initiative`, `neyvia.nightshift.recap`, `neyvia.nightshift.recap_seen`, `neyvia.nightshift.recipes`, `neyvia.nightshift.repair`, `neyvia.nightshift.reparent`, `neyvia.nightshift.resources`, `neyvia.nightshift.scheduler`, `neyvia.nightshift.start`, `neyvia.nightshift.stop`, `neyvia.nightshift.summary`, `neyvia.nightshift.task`, `neyvia.nightshift.tasks`, `neyvia.nightshift.tick`.
- **Manual:** [efficiency.cl](../../manuals/cl/efficiency.cl), [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [nightshift.cl](../../manuals/cl/nightshift.cl), [nightshift-loop.cl](../../manuals/cl/nightshift-loop.cl), [suggest.cl](../../manuals/cl/suggest.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `nightshift.loop.recap`, `nightshift.loop.recap-seen`, `nightshift.loop.repair-task`, `p22.nightshift.local-policy-ui-journey`, `suggest.owner.lifecycle`.
- **Dependencies:** [backend.danger_access](../backend.danger_access/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.neyvia_suggest](../backend.neyvia_suggest/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.nightshift](../backend.nightshift/README.md), [backend.nightshift_ledger](../backend.nightshift_ledger/README.md), [backend.nightshift_repair](../backend.nightshift_repair/README.md), [backend.nightshift_resources](../backend.nightshift_resources/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / efficiency.
- **Files:** [src/grant_agent/neyvia_nightshift.py](../../src/grant_agent/neyvia_nightshift.py).
