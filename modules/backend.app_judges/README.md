# app_judges

LAYA judges for the integrated apps: a Unity run, a Roblox place with its play test, a security scan and a file

- **Public API:** `adapter`, `file_facts`, `holds_format`, `holds_packed_parts`, `holds_text`, `judge`, `play_tests`, `read_file`, `scan_record`, `unity_run_dir`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.__init__](../backend.__init__/README.md), [backend.app_desks](../backend.app_desks/README.md), [backend.neyvia_rea](../backend.neyvia_rea/README.md), [backend.rea_formats](../backend.rea_formats/README.md), [backend.rea_security](../backend.rea_security/README.md), [backend.read_apart](../backend.read_apart/README.md), [backend.roblox_studio](../backend.roblox_studio/README.md), [backend.scene_core.__init__](../backend.scene_core.__init__/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/app_judges.py](../../src/grant_agent/app_judges.py).
