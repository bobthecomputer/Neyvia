# neyvia_accounts

Neyvia accounts: who can sign in to this PC's Neyvia, and where they are signed in.

- **Public API:** `AccountError`, `PasswordTries`, `describe_device`, `environment_managed`, `handle_account_command`, `list_accounts`, `owner_is_here`, `password_caller`, `request_device`, `respond_account_command`, `right_password`, `session_identity`, `update_account`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `neyvia-core.account-devices`.
- **Dependencies:** [backend.connected_media_tickets](../backend.connected_media_tickets/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.proofs_d_neyvia](../backend.proofs_d_neyvia/README.md), [backend.signed_out_devices](../backend.signed_out_devices/README.md), [backend.web_backend](../backend.web_backend/README.md), [backend.web_push_sign_ins](../backend.web_push_sign_ins/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/neyvia_accounts.py](../../src/grant_agent/neyvia_accounts.py).
