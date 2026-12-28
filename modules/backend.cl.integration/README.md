# integration

Adapt the grounded manual archive and original gateway to CL 1.1.

- **Public API:** `compact_help`, `index_lines`, `learned_lines`, `make_host`, `procedure_goal`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `browser.action.receipt-verified`, `cl.help-opens-with-real-calls`, `harness.help-compact`, `harness.learned-in-manual`, `image.procedures.options`, `p22.compiled-command`, `p22.deliverable-outcome`, `p22.manual-cache`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.chat_reading](../backend.chat_reading/README.md), [backend.cl.examples](../backend.cl.examples/README.md), [backend.cl.host](../backend.cl.host/README.md), [backend.cl.manuals](../backend.cl.manuals/README.md), [backend.cl.protocol](../backend.cl.protocol/README.md), [backend.cl.terminal_receipts](../backend.cl.terminal_receipts/README.md), [backend.cl.tokens](../backend.cl.tokens/README.md), [backend.native_access](../backend.native_access/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_awareness](../backend.neyvia_awareness/README.md), [backend.neyvia_impact](../backend.neyvia_impact/README.md), [backend.neyvia_manuals](../backend.neyvia_manuals/README.md), [backend.paul_manual](../backend.paul_manual/README.md), [backend.proofs_d_native](../backend.proofs_d_native/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/cl/integration.py](../../src/grant_agent/cl/integration.py).
