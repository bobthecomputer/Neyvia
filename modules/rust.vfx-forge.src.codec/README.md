# codec

Byte formats, hand-written so the crate needs nothing from crates.io: indexed PNG (fixed-Huffman deflate with run and row-above matches, which is all a cel-banded sheet needs), base64 and the (value, run) RLE the Luau decoder reads.

- **Public API:** No separately exported API; use the owning module..
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [rust/vfx-forge/src/codec.rs](../../rust/vfx-forge/src/codec.rs).
