# provider_state_io

Write a file only this account may read. It is private from the moment it exists: made first and restricted

- **Public API:** `ProviderStateDirectory`, `open_provider_state_directory`, `write_private_text`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.durability](../backend.durability/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/provider_state_io.py](../../src/grant_agent/provider_state_io.py).
