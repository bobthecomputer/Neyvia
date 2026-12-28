# rea_hashlink

HashLink bytecode (HLB, as embedded in a game's exe or as hlboot.dat) read into REA facts: classes with fields and

- **Public API:** `HLError`, `Reader`, `classes`, `describe_class`, `describe_function`, `describe_instructions`, `find`, `index`, `lineage`, `literal_users`, `probe`, `probe_apart`, `read`, `type_name`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl), [rea.cl](../../manuals/cl/rea.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** `rea.hashlink.hooks`.
- **Dependencies:** [backend.rea_formats](../backend.rea_formats/README.md), [backend.rea_hashlink_pe](../backend.rea_hashlink_pe/README.md), [backend.read_apart](../backend.read_apart/README.md).
- **Owner:** Neyvia / rea.
- **Files:** [src/grant_agent/rea_hashlink.py](../../src/grant_agent/rea_hashlink.py).
