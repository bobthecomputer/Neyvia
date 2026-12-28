"""Small transactional projections used by the conversation roster."""
from __future__ import annotations

import sqlite3


RUNTIME = ("COALESCE(NULLIF(json_extract(metadata_json, '$.runtimeResult.runtime'), ''), "
           "NULLIF(json_extract(metadata_json, '$.runtime'), ''))")
BACKING = ("CASE WHEN COALESCE(json_extract(metadata_json, '$.runtimeResult.runtime'), "
           "json_extract(metadata_json, '$.runtime')) = 'codex' THEN "
           "NULLIF(json_extract(metadata_json, '$.runtimeResult.externalRuntimeSessionId'), '') END")


def _fill_missing(connection: sqlite3.Connection) -> None:
    """Add both columns to the turns of an earlier Neyvia in one pass, and write only the turns that have a value: each
    write copies a turn's whole receipt, which took most of the first start after an update with a large history."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(conversation_turns)")}
    missing = {name: value for name, value in {"runtime_id": RUNTIME, "backing_codex_thread_id": BACKING}.items() if name not in columns}
    if not missing:
        return
    for name in missing:
        connection.execute(f"ALTER TABLE conversation_turns ADD COLUMN {name} TEXT")
    connection.execute("UPDATE conversation_turns SET " + ", ".join(f"{name} = {value}" for name, value in missing.items())
                       + " WHERE " + " OR ".join(f"({value}) IS NOT NULL" for value in missing.values()))


def install_runtime_projection(connection: sqlite3.Connection) -> None:
    """Materialize only the runtime name, never copy the potentially huge receipt.

    Triggers keep imports, edits and ordinary appends on the same transaction as
    their source. Deletion naturally exposes the previous runtime-bearing turn.
    The partial covering index lets lists avoid loading metadata altogether.
    """
    _fill_missing(connection)
    for event in ("INSERT", "UPDATE OF metadata_json"):
        name = "conversation_turn_runtime_" + ("insert" if event == "INSERT" else "update")
        connection.execute(f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON conversation_turns "
                           f"BEGIN UPDATE conversation_turns SET runtime_id = {RUNTIME} "
                           "WHERE turn_id = NEW.turn_id; END")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_turn_runtime_recent ON conversation_turns "
                       "(conversation_id, created_at DESC, turn_id DESC, runtime_id) WHERE runtime_id IS NOT NULL")


def install_backing_projection(connection: sqlite3.Connection) -> None:
    """Backfill pre-tag native Codex identities once; titles never prove ownership."""
    _fill_missing(connection)
    for event in ("INSERT", "UPDATE OF metadata_json"):
        name = "conversation_backing_" + ("insert" if event == "INSERT" else "update")
        connection.execute(f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON conversation_turns "
                           f"BEGIN UPDATE conversation_turns SET backing_codex_thread_id = {BACKING} "
                           "WHERE turn_id = NEW.turn_id; END")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_turn_codex_backing ON conversation_turns "
                       "(backing_codex_thread_id, conversation_id) WHERE backing_codex_thread_id IS NOT NULL")
