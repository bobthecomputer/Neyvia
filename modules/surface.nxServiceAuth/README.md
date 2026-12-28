# nxServiceAuth

The desktop app's page (http://tauri.localhost) is another site than the PC service (http://127.0.0.1:47881), so its webview never sends the service's SameSite=Lax session cookie and every service call answered 401.

- **Public API:** `acceptServiceSession`, `installServiceAuth`, `needsServiceFetch`, `serviceOrigin`, `serviceRefusal`, `watchServiceRefusal`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [web.phoneRouting](../web.phoneRouting/README.md).
- **Owner:** Neyvia / nxServiceAuth.
- **Files:** [web/src/neyvia/next/nxServiceAuth.js](../../web/src/neyvia/next/nxServiceAuth.js).
