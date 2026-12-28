# x_following_sources

Raised when a source cannot provide truthful following or timeline data.

- **Public API:** `XFollowingSourceError`, `collect_following_digest_sources`, `fetch_following_accounts`, `fetch_folo_timeline`, `normalize_x_handle`, `utc_now_iso`, `write_following_source_bundle`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `proofs-e-wz.x-artifacts`, `proofs-e-wz.x-following`, `proofs-e-wz.x-handle`, `proofs-e-wz.x-public-timelines`.
- **Dependencies:** [backend.proofs_e_wz](../backend.proofs_e_wz/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/x_following_sources.py](../../src/grant_agent/x_following_sources.py).
