# build_route_vocab

Build the words by which LAYA proposes a manual for a request, from the manuals that ship.

- **Public API:** `corpus_text`, `fold`, `goals`, `labelled`, `lesson_words`, `main`, `requests`, `shipped`, `tool_layers`, `vocab_text`, `vocabulary`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [tools/laya/build_route_vocab.py](../../tools/laya/build_route_vocab.py).
