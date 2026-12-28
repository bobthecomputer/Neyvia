# NxStorySummary

The recap (lead + changed / proof / still open / waiting on you) when the model wrote one; older saved summaries still read as their paragraph.

- **Public API:** `StorySummary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `verify.summary.appears-or-says-why`.
- **Dependencies:** [surface.NxRecap](../surface.NxRecap/README.md).
- **Owner:** Neyvia / NxStorySummary.
- **Files:** [web/src/neyvia/next/NxStorySummary.jsx](../../web/src/neyvia/next/NxStorySummary.jsx).

# nxStorySummary

Styles nxStorySummary with Neyvia's shared theme tokens.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [web/src/neyvia/next/nxStorySummary.css](../../web/src/neyvia/next/nxStorySummary.css).
