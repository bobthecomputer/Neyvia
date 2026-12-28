# tool_stats

Measure how Neyvia chats use tools: calls, failures by cause, durations, and how much shell time was really file work.

- **Public API:** `build_report`, `failure_cause`, `is_failed`, `load_calls`, `main`, `median`, `parse_args`, `pct`, `percentile`, `print_compare`, `print_report`, `replay`, `stream_files`, `to_epoch`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.native_commands](../backend.native_commands/README.md), [backend.tool_repair](../backend.tool_repair/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/tool_stats.py](../../scripts/tool_stats.py).
