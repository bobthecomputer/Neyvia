# neyvia_files_tools

Files app: a file explorer over Home, the workspace and project folders.

- **Public API:** `bin_records`, `binned_items`, `byte_range`, `call_files`, `closed_to_agents`, `entry`, `guard`, `in_bin`, `is_link`, `item_path`, `list_folder`, `media_file`, `mkdir`, `move`, `move_target`, `open_with`, `parse_recycle_info`, `place_of`, `places`, `recycle`, `remember_opened`, `restore`, `same_item`, `serve_raw`, `stat_path`, `to_undo`, `tool_specs`, `trash`, `undo`.
- **Manual:** [files.cl](../../manuals/cl/files.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `files.mkdir-durable`, `files.move-conservation`, `files.no-overwrite`, `files.recycle-record`, `files.relative-path-own-root`, `files.trash-recoverable`, `files.undo-once`, `media-review.play`, `outputs.backend-publication-byte-recovery`.
- **Dependencies:** [backend.agent_cleanup](../backend.agent_cleanup/README.md), [backend.caller_paths](../backend.caller_paths/README.md), [backend.file_links](../backend.file_links/README.md), [backend.folder_moves](../backend.folder_moves/README.md), [backend.folder_rights](../backend.folder_rights/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.native_access](../backend.native_access/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md), [backend.neyvia_notes_tools](../backend.neyvia_notes_tools/README.md), [backend.neyvia_pdf_tools](../backend.neyvia_pdf_tools/README.md), [backend.neyvia_ui_client](../backend.neyvia_ui_client/README.md), [backend.neyvia_workspace_tools](../backend.neyvia_workspace_tools/README.md), [backend.proofs_notes_files](../backend.proofs_notes_files/README.md), [backend.search_words](../backend.search_words/README.md), [backend.text_encoding](../backend.text_encoding/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / files.
- **Files:** [src/grant_agent/neyvia_files_tools.py](../../src/grant_agent/neyvia_files_tools.py).
