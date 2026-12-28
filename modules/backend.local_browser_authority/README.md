# local_browser_authority

Owner-configured local control origins shared by MCP and extension workers.

- **Public API:** `answer_request`, `approved_browser_url`, `capture_authority`, `current_capture_authority`, `current_page_rule`, `guard_browser_page`, `hold_requests`, `keep_off_own_screens`, `only_allowed_requests`, `own_screen`, `page_rule`, `under_page_rule`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.browser_ports](../backend.browser_ports/README.md), [backend.browser_site_policy](../backend.browser_site_policy/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/local_browser_authority.py](../../src/grant_agent/local_browser_authority.py).
