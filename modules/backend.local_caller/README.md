# local_caller

Who is really at the other end of a request to this PC's service.

- **Public API:** `asked_by_person`, `carries_a_key`, `decides_at`, `decides_for_person`, `foreign_page`, `forwarded`, `from_browser`, `listener_account`, `no_proxy_for`, `on_this_pc`, `open_local`, `open_url`, `peer_account`, `refuses_page`, `refuses_page_read`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [nightshift.cl](../../manuals/cl/nightshift.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `autonomy.next.move`, `packs.grant-time`, `packs.start.card`, `packs.start.switch`, `packs.trusted-folders`.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / nightshift.
- **Files:** [src/grant_agent/local_caller.py](../../src/grant_agent/local_caller.py).
