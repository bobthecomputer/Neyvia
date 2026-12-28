# self_check

The self-check: every proof group of this version, each with its own result, its reason in plain words and its time.

- **Public API:** `Inputs`, `clear_work`, `could_not_run`, `groups`, `last_results`, `main`, `order`, `pass_record`, `run`, `run_group`, `still_holds`, `summary`, `verdict`, `what_matters`, `work_folders`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [proofs.cl](../../manuals/cl/proofs.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `selfcheck.every-group-answers`, `selfcheck.one-never-holds-the-rest`, `selfcheck.plain-reason`, `selfcheck.unchanged-pass-kept`, `selfcheck.unfinished-is-partial`, `verify.self-check.plain`.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.contract_gate](../backend.contract_gate/README.md), [backend.contract_measurements](../backend.contract_measurements/README.md), [backend.contract_resources](../backend.contract_resources/README.md), [backend.durability](../backend.durability/README.md), [backend.proof_contracts](../backend.proof_contracts/README.md), [backend.proof_verifier](../backend.proof_verifier/README.md), [backend.resource_admission](../backend.resource_admission/README.md), [backend.runs_root](../backend.runs_root/README.md), [backend.worker_wall](../backend.worker_wall/README.md).
- **Owner:** Neyvia / proofs.
- **Files:** [src/grant_agent/self_check.py](../../src/grant_agent/self_check.py).
