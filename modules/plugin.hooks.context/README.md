# context

Bootstrap, the one static system-prompt section, fresh context blocks, and the per-prompt state diff.

- **Public API:** `sectionText`, `withSection`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `chat.main.mod`.
- **Dependencies:** [plugin.hooks.client](../plugin.hooks.client/README.md), [plugin.hooks.session](../plugin.hooks.session/README.md), [plugin.hooks.tools](../plugin.hooks.tools/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [plugins/neyvia/hooks/context.ts](../../plugins/neyvia/hooks/context.ts).
