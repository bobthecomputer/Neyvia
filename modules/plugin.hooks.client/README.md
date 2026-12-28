# client

Shared plumbing for the Neyvia mod: where the local Neyvia app is, how to sign in, and one fetch that never hangs a turn.

- **Public API:** `FAST_MS`, `MOD_PATH`, `SIGNIN_MS`, `asArray`, `configure`, `etagOf`, `mark`, `net`, `query`, `text`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** None statically declared.
- **Owner:** Neyvia / neyvia.
- **Files:** [plugins/neyvia/hooks/client.ts](../../plugins/neyvia/hooks/client.ts).
