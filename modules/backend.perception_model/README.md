# perception_model

Time-independent glTF scene observations, with asset-local detail handles.

- **Public API:** `check_geometry_counts`, `clips`, `compact_rows`, `material_rows`, `observe_model`, `pose`, `render`, `rounded`, `transforms`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [perception.cl](../../manuals/cl/perception.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `model.geometry-counts`.
- **Dependencies:** [backend.model_geometry](../backend.model_geometry/README.md), [backend.model_gltf](../backend.model_gltf/README.md).
- **Owner:** Neyvia / perception.
- **Files:** [src/grant_agent/perception_model.py](../../src/grant_agent/perception_model.py).
