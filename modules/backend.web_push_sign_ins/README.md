# web_push_sign_ins

Whose phone messages end when a device is signed out.

- **Public API:** `end_messages`, `move_messages`, `record_for`, `resume_messages`, `still_signed_in`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.delivery_receipt](../backend.delivery_receipt/README.md), [backend.neyvia_accounts](../backend.neyvia_accounts/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.signed_out_devices](../backend.signed_out_devices/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/web_push_sign_ins.py](../../src/grant_agent/web_push_sign_ins.py).
