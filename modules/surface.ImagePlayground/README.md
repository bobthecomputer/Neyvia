# ImagePlayground

A library thumbnail that is honest about loading: a soft shimmer while the file arrives, the picture fading in once decoded, and a quiet card saying the file isn't on this PC when it can't be read (receipts can outlive their images).

- **Public API:** `ArtifactThumb`.
- **Manual:** [image-studio.cl](../../manuals/cl/image-studio.cl), [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `image.library.missing-file`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / ImagePlayground.
- **Files:** [web/src/neyvia/ImagePlayground.jsx](../../web/src/neyvia/ImagePlayground.jsx).
