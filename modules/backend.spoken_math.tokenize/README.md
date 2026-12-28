# tokenize

Stage 2: turn normalised words into math tokens with the lexicon.

- **Public API:** `Tok`, `context_case`, `math_structures`, `phrase_table`, `tokenize`, `unit_table`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.spoken_math.__init__](../backend.spoken_math.__init__/README.md), [backend.spoken_math.normalize](../backend.spoken_math.normalize/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/spoken_math/tokenize.py](../../src/grant_agent/spoken_math/tokenize.py).
