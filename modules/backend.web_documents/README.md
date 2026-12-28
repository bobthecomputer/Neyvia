# web_documents

Persistent immutable fetched documents, bounded continuations and grounded citations.

- **Public API:** `WebDocuments`, `decoded`, `tool_specs`, `web.body`, `web.cite`, `web.dedupe`, `web.passages`, `web.read`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [tools-depth.cl](../../manuals/cl/tools-depth.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `manual-checks.tools-depth.cached-and-owned-body`.
- **Dependencies:** [backend.file_links](../backend.file_links/README.md), [backend.result_stamp](../backend.result_stamp/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/web_documents.py](../../src/grant_agent/web_documents.py).
