# state_recovery

What Neyvia does when one of its own files on this computer is damaged.

- **Public API:** `CannotRepair`, `ChatsUnreadable`, `MendingConnection`, `PutRight`, `WholeRecords`, `bad_name`, `damaged`, `database_address`, `each_record`, `helping`, `in_order`, `keep_copy`, `keep_if_damaged`, `look_again`, `lost_of`, `mend`, `mend_all`, `mending`, `move_aside`, `not_json`, `notice`, `once_more`, `open_again`, `open_or_replace`, `read_quietly`, `read_saved`, `read_to_replace`, `readable`, `reads_again`, `repeats`, `report`, `say`, `say_once`, `shows_damage`, `sound`, `started`, `starting`, `stays_damaged`, `take_lock`, `tell`, `use_wal`, `watched`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [backend.durability](../backend.durability/README.md), [backend.kept_databases](../backend.kept_databases/README.md), [backend.neyvia_notify](../backend.neyvia_notify/README.md), [backend.ui_command_bus](../backend.ui_command_bus/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [src/grant_agent/state_recovery.py](../../src/grant_agent/state_recovery.py).
