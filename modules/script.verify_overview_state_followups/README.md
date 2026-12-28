# verify_overview_state_followups

', route => { const path = new URL(route.request().url()).pathname; if (path === '/api/ui/attention') return route.fulfill({ json: { ok: true, data: { events: [], cursor: '0', unread: 0 } } }); if (path === '/api/ui/attention/settings') ret

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/verify_overview_state_followups.mjs](../../scripts/verify_overview_state_followups.mjs).
