# media_review

Media review alerts (scripts/media_review_watch.py) reach a Claude Code session as they reach the Neyvia app: the watcher publishes each problem report to Outputs, and this module reads the newest reports through Neyvia's own neyvia.artifac

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [media-review.cl](../../manuals/cl/media-review.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `media-review.alert`.
- **Dependencies:** [plugin.hooks.client](../plugin.hooks.client/README.md), [plugin.hooks.session](../plugin.hooks.session/README.md).
- **Owner:** Neyvia / media-review.
- **Files:** [plugins/neyvia/hooks/media_review.ts](../../plugins/neyvia/hooks/media_review.ts).
