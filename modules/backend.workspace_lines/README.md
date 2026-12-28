# workspace_lines

Line-anchored edits, adapted from oh-my-pi's hashline mode (can1357/oh-my-pi, crates/pi-edit).

- **Public API:** `apply_ops`, `content_hash`, `decoded`, `edit`, `file_tag`, `numbered_view`, `observed_records`, `record_seen`, `seen_ranges`, `split_lines`, `tool_spec`, `validate_ops`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [tools-depth.cl](../../manuals/cl/tools-depth.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `tools-depth.workspace-edit`, `tools-depth.workspace-edit-binding`.
- **Dependencies:** [backend.file_links](../backend.file_links/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.project_privacy](../backend.project_privacy/README.md), [backend.text_encoding](../backend.text_encoding/README.md).
- **Owner:** Neyvia / tools-depth.
- **Files:** [src/grant_agent/workspace_lines.py](../../src/grant_agent/workspace_lines.py).
