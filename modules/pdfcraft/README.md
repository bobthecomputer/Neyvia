# PdfCraft

Agent-usable PdfCraft (ArtCraft/storytold, an Acrobat-style PDF editor) from your own copy, headless: engine commands, real round trips, every output observed by Neyvia.

- **Public API:** `neyvia.mod.pdfcraft.commands`, `neyvia.mod.pdfcraft.convert`, `neyvia.mod.pdfcraft.info`, `neyvia.mod.pdfcraft.judge`, `neyvia.mod.pdfcraft.link`, `neyvia.mod.pdfcraft.pack`, `neyvia.mod.pdfcraft.run`, `neyvia.mod.pdfcraft.status`, `neyvia.mod.pdfcraft.verify`, `neyvia.mod.pdfcraft.window`.
- **Manual:** [pdfcraft.cl](../../manuals/cl/pdfcraft.cl).
- **Contracts:** `run modules.verify-map()`, `run pdfcraft.verify-greeting()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.craft_apps](../backend.craft_apps/README.md), [craft](../craft/README.md).
- **Owner:** Marketplace / Mods.
- **Files:** [apps/pdfcraft/host-contract.json](../../apps/pdfcraft/host-contract.json), [apps/pdfcraft/manual.cl](../../apps/pdfcraft/manual.cl), [apps/pdfcraft/neyvia.module.json](../../apps/pdfcraft/neyvia.module.json), [apps/pdfcraft/pdfcraft_mod.py](../../apps/pdfcraft/pdfcraft_mod.py).
