# tool_doors

Eleven doors instead of a thousand tools (15 Dec 2026).

- **Public API:** `Row`, `ask`, `choose`, `described`, `door_of`, `entering`, `fit`, `listed_specs`, `mark`, `may_look`, `menu`, `nearest`, `noted`, `problem`, `read_arguments`, `recipe`, `registry_handler`, `resolve_name`, `seen`, `specs`, `table`, `through`, `tool_names`, `tools_behind`, `unknown`, `welcome`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `doors.first-call`, `doors.never-wider`, `doors.table`, `paths.caller-folder`.
- **Dependencies:** [backend.caller_paths](../backend.caller_paths/README.md), [backend.cl_repair](../backend.cl_repair/README.md), [backend.native_access](../backend.native_access/README.md), [backend.native_arguments](../backend.native_arguments/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.plain_names](../backend.plain_names/README.md), [backend.tool_intent](../backend.tool_intent/README.md), [backend.tool_map](../backend.tool_map/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/tool_doors.py](../../src/grant_agent/tool_doors.py).
