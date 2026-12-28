# rea_hashlink_debug

Opt-in crash evidence for one HashLink process created on its owned desktop.

- **Public API:** `CREATE_PROCESS_DEBUG_INFO`, `CREATE_THREAD_DEBUG_INFO`, `DEBUG_EVENT`, `DEBUG_UNION`, `EXCEPTION_DEBUG_INFO`, `EXCEPTION_RECORD`, `FLOATING_SAVE_AREA`, `LOAD_DLL_DEBUG_INFO`, `OUTPUT_DEBUG_STRING_INFO`, `OwnedCrashTrace`, `WOW64_CONTEXT`, `layout_contract`, `validate_debug`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/rea_hashlink_debug.py](../../src/grant_agent/rea_hashlink_debug.py).
