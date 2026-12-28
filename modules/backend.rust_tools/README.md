# rust_tools

Shared runner for Neyvia's Rust asset tools (rust/<crate>): find the binary, run it hidden, read its one JSON line.

- **Public API:** `binary`, `exe_name`, `hidden`, `missing`, `resolved`, `run_json`, `setup_hint`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.cl.host](../backend.cl.host/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/rust_tools.py](../../src/grant_agent/rust_tools.py).
