# content_search

Account-isolated, bounded, process-local connected transcript search.

- **Public API:** `ContentSearch`, `current_access`, `query_parts`, `search_access`, `title_match`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `c7.chat-literal-output-decisions`.
- **Dependencies:** [backend.connected_sessions.registry](../backend.connected_sessions.registry/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.search_words](../backend.search_words/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/connected_sessions/content_search.py](../../src/grant_agent/connected_sessions/content_search.py).
