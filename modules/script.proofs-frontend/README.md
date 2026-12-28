# proofs-frontend

Run manual observers and goal procedures in an isolated, persisted scratch root.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `dictation.anchor`, `dictation.answer`, `dictation.commands`, `dictation.delete-sentence`, `dictation.edit`, `dictation.join`, `dictation.overlap`, `dictation.preview`, `dictation.providers`, `dictation.reveal`, `dictation.scratch`, `dictation.sentence-boundary`, `dictation.sentence-state`.
- **Dependencies:** [surface.nxDictationContracts](../surface.nxDictationContracts/README.md), [surface.nxDictationEdit](../surface.nxDictationEdit/README.md), [surface.nxDictationProviders](../surface.nxDictationProviders/README.md), [surface.nxDictationReveal](../surface.nxDictationReveal/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [scripts/proofs-frontend.mjs](../../scripts/proofs-frontend.mjs).
