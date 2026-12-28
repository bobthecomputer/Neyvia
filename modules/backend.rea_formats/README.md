# rea_formats

Static, execution-free readers for shipped artifacts: PE/ELF/Mach-O layout, strings, archives, ASAR, SQLite, Go and Rust build metadata.

- **Public API:** `FormatError`, `Mapped`, `asar_files`, `asar_header`, `asar_read`, `asar_read_unpacked`, `cut_off`, `detect_format`, `extract_strings`, `go_buildinfo`, `inspect_sqlite`, `inventory_tar`, `inventory_zip`, `parse_elf`, `parse_macho`, `parse_pe`, `rust_audit_info`, `section_lookup_for`, `sha256_file`, `subject_for`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.evidence.recorded`, `rea.hashlink.hooks`.
- **Dependencies:** [backend.rea_hashlink](../backend.rea_hashlink/README.md), [backend.state_recovery](../backend.state_recovery/README.md).
- **Owner:** Neyvia / rea.
- **Files:** [src/grant_agent/rea_formats.py](../../src/grant_agent/rea_formats.py).
