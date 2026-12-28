# fading_memory

Fading memory: an append-only log of one-line notes with a constant-size, age-faded wake packet.

- **Public API:** `FadingLedger`, `clip`, `cover`, `fold`, `ledger_for`, `scope_slug`, `stamp`.
- **Manual:** [memory.cl](../../manuals/cl/memory.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `memory.fading-ledger`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / memory.
- **Files:** [src/grant_agent/fading_memory.py](../../src/grant_agent/fading_memory.py).
