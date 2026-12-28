# neyvia_remote

Live, owner-consented remote windows on T16's background preview service.

- **Public API:** `Indicator`, `NoRedirect`, `RemoteError`, `RemoteService`, `call`, `forward_desktop`, `serve_http`, `service_for`, `neyvia.remote.log`, `neyvia.remote.snapshot`, `neyvia.remote.state`, `neyvia.remote.windows`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [neyvia-core.cl](../../manuals/cl/neyvia-core.cl), [remote.cl](../../manuals/cl/remote.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `control.desktop-remote-origin`, `d.host.remote-transport`, `remote.checks.bound`, `remote.invite.single-use`, `remote.kill.stops-now`, `remote.password.refused`.
- **Dependencies:** [backend.connected_sessions.codex_host](../backend.connected_sessions.codex_host/README.md), [backend.connected_sessions.forward](../backend.connected_sessions.forward/README.md), [backend.cua_native](../backend.cua_native/README.md), [backend.local_caller](../backend.local_caller/README.md), [backend.neyvia_browser](../backend.neyvia_browser/README.md), [backend.neyvia_cua](../backend.neyvia_cua/README.md), [backend.neyvia_devices](../backend.neyvia_devices/README.md), [backend.person_windows](../backend.person_windows/README.md), [backend.signed_out_devices](../backend.signed_out_devices/README.md), [backend.web_backend](../backend.web_backend/README.md).
- **Owner:** Neyvia / neyvia-core.
- **Files:** [src/grant_agent/neyvia_remote.py](../../src/grant_agent/neyvia_remote.py).
