# rea_security

OMP-style vulnerability lookup and read-only security scan: dependency inventories matched against OSV, NVD and the CISA KEV catalogue.

- **Public API:** `Cache`, `epss_scores`, `inventory_dependencies`, `kev_catalog`, `nvd_lookup`, `osv_query`, `osv_vulnerability`, `program_protections`, `read_dependency_file`, `security_scan`, `subject_digest`, `vuln_lookup`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.security.offline-readonly`.
- **Dependencies:** [backend.rea_formats](../backend.rea_formats/README.md), [backend.read_apart](../backend.read_apart/README.md).
- **Owner:** Neyvia / rea.
- **Files:** [src/grant_agent/rea_security.py](../../src/grant_agent/rea_security.py).
