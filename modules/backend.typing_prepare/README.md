# typing_prepare

While a person types in a chat: get that chat's project ready, without spending anything (plan 40 #34).

- **Public API:** `enabled`, `likely_files`, `named_files`, `prepare`, `stop`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.typing.prepare-safe`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.tokens](../backend.cl.tokens/README.md), [backend.warm_sessions](../backend.warm_sessions/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/typing_prepare.py](../../src/grant_agent/typing_prepare.py).
