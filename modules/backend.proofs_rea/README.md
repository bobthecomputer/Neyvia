# proofs_rea

Contracts for the rea toolset (reverse engineering with Evidence) and the game-mod workflow, checked where the effect happens.

- **Public API:** `ProofFailure`, `check_evidence`, `check_hashlink`, `check_hashlink_branch_policy`, `check_hashlink_build`, `check_hashlink_build_observer`, `check_hashlink_exception_closure_types`, `check_hashlink_function_budget`, `check_hashlink_instrumentation`, `check_hashlink_live_native_abi`, `check_hashlink_native_imports`, `check_hashlink_runtime_preflight`, `check_javascript`, `check_managed`, `check_mod_film`, `check_mod_run`, `check_mod_workflow`, `check_security`, `check_sensitive`, `check_unknowns`, `check_upstream`, `hashlink_fixture`, `luanti_install`, `self_check`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `gamedev.mod.create-verify-sandbox`, `gamedev.mod.film-client`, `gamedev.mod.run-headless`, `rea.evidence.recorded`, `rea.hashlink.build-observer`, `rea.hashlink.hooks`, `rea.hashlink.instrumentation`, `rea.hashlink.patch-build`, `rea.hashlink.runtime-preflight`, `rea.javascript.graph`, `rea.managed.il-trace`, `rea.security.offline-readonly`, `rea.sensitive.refused`, `rea.unknowns.ledger`, `rea.upstream.allowlist`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.cl.__init__](../backend.cl.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.manual_check_proof](../backend.manual_check_proof/README.md), [backend.native_tools](../backend.native_tools/README.md), [backend.neyvia_gamedev](../backend.neyvia_gamedev/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md), [backend.rea_formats](../backend.rea_formats/README.md), [backend.rea_game](../backend.rea_game/README.md), [backend.rea_game_film](../backend.rea_game_film/README.md), [backend.rea_hashlink_observer](../backend.rea_hashlink_observer/README.md), [backend.rea_hashlink_pe](../backend.rea_hashlink_pe/README.md), [backend.runs_root](../backend.runs_root/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/proofs_rea.py](../../src/grant_agent/proofs_rea.py).
