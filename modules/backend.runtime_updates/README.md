# runtime_updates

A final release sorts above its release candidates, even when the candidate ends in a number.

- **Public API:** `compare_npm_versions`, `compare_version_tokens`, `latest_compatible_npm_version`, `latest_hermes_release`, `latest_npm_release`, `latest_openclaw_release`, `latest_opencode_release`, `latest_pypi_release`, `node_engine_satisfied`, `normalize_hermes_version`, `normalize_openclaw_version`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `d.runtime.version.order`, `p22.release-parsing`.
- **Dependencies:** [backend.github_release_source](../backend.github_release_source/README.md), [backend.proofs_d_runtime](../backend.proofs_d_runtime/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/runtime_updates.py](../../src/grant_agent/runtime_updates.py).
