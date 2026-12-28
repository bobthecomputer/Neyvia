# proofs_dictation

Executable dictation policy contracts shared by every production entry point.

- **Public API:** `after`, `before`, `check_prompt`, `provider_checks`, `self_check`, `transcribe_checks`, `validate_stream`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `dictation.browser.local-only`, `dictation.capture.cancel-pending`, `dictation.names.persisted`, `dictation.names.scoped`, `dictation.prompt.commands`, `dictation.prompt.route`, `dictation.prompt.structure`, `dictation.provider.fallback`, `dictation.provider.finalise`, `dictation.provider.partials`, `dictation.stream.preallocation`, `dictation.transcribe.heard`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.dictation_effects](../backend.cl.dictation_effects/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.neyvia_prompt_dictation](../backend.neyvia_prompt_dictation/README.md), [backend.proof_ports](../backend.proof_ports/README.md), [backend.proofs_trust_misc](../backend.proofs_trust_misc/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_dictation.py](../../src/grant_agent/proofs_dictation.py).
