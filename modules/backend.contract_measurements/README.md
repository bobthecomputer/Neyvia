# contract_measurements

Reuse source-bound execution of passing outcomes, never declared ownership.

- **Public API:** `admission`, `bound_digest`, `code_units`, `digest`, `executable_lines`, `fresh`, `harness_exempt`, `hashes`, `impacted`, `import_index`, `inputs_unchanged`, `known_failure_record`, `measured_record`, `outcome_passes`, `owned_receipt`, `reach_bindings`, `reach_valid`, `read_cache`, `scope_binding`, `source_path`, `spec_digest`, `write_cache`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `p22.function-reuse`, `p22.measured-coverage`, `p22.path-policy-outcomes`, `selfcheck.unchanged-pass-kept`.
- **Dependencies:** [backend.contract_gate](../backend.contract_gate/README.md), [backend.durability](../backend.durability/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/contract_measurements.py](../../src/grant_agent/contract_measurements.py).
