# signed_out_devices

Which of the owner's own devices have to type the password again.

- **Public API:** `Caller`, `caller`, `device_at`, `end_remote_control`, `end_with`, `environment_password`, `holds_nothing`, `link_state`, `link_waits`, `listed`, `lists`, `named`, `needs_password`, `node_at`, `refuses`, `same_device`, `shared_lists`, `sign_out`, `sign_out_everything`, `sign_out_here`, `trust`, `trust_in`, `was_signed_out`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.connected_media_tickets](../backend.connected_media_tickets/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md), [backend.web_backend](../backend.web_backend/README.md), [backend.web_push_sign_ins](../backend.web_push_sign_ins/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/signed_out_devices.py](../../src/grant_agent/signed_out_devices.py).
