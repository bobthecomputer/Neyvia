# rea_effects

CL effect family for neyvia.rea.*: inspections are reads that only add Evidence records; the three ledger writers are observed through the ledger itself.

- **Public API:** `checks_for`, `readonly`, `snapshot_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.sensitive.refused`, `rea.unknowns.ledger`.
- **Dependencies:** [backend.cl.effects](../backend.cl.effects/README.md), [backend.neyvia_game_mods](../backend.neyvia_game_mods/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md).
- **Owner:** Neyvia / rea.
- **Files:** [src/grant_agent/cl/rea_effects.py](../../src/grant_agent/cl/rea_effects.py).
