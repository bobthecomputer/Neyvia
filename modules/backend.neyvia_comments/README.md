# neyvia_comments

Workspace comments: immutable events, derived current view and real session delivery.

- **Public API:** `Store`, `anchor`, `author_of`, `call`, `changed`, `compose`, `deliver`, `listing`, `mutate`, `one_line`, `place`, `places`, `said`, `send`, `text`, `neyvia.comments.add`, `neyvia.comments.list`, `neyvia.comments.resolve`, `neyvia.comments.send`.
- **Manual:** [comments.cl](../../manuals/cl/comments.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `comments.append-only`, `comments.send`.
- **Dependencies:** [backend.agents_message](../backend.agents_message/README.md), [backend.browser_owner_steps](../backend.browser_owner_steps/README.md), [backend.claude_code_host](../backend.claude_code_host/README.md), [backend.connected_sessions.authors](../backend.connected_sessions.authors/README.md), [backend.memory_recall](../backend.memory_recall/README.md), [backend.state_recovery](../backend.state_recovery/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / comments.
- **Files:** [src/grant_agent/neyvia_comments.py](../../src/grant_agent/neyvia_comments.py).
