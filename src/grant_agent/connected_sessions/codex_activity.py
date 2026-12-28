"""Bounded provider activity observations; no timestamp is refreshed by polling."""
from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from ..state_recovery import database_address
from .codex_items import newest_rows, newest_row_time, iso_from_seconds


@lru_cache(maxsize=1024)
def _times(path: str, size: int, modified: int) -> tuple[str | None, str | None, str | None]:
    def said(kind: str) -> str | None:
        return next((row.get("timestamp") for row in newest_rows(Path(path), 256 * 1024, kind.encode())
                     if row.get("type") == "event_msg" and isinstance(row.get("payload"), dict) and row["payload"].get("type") == kind), None)
    latest = newest_row_time(newest_rows(Path(path), 256 * 1024), time.time())
    user, assistant = said("user_message"), said("agent_message")
    return iso_from_seconds(latest) if latest else None, user, assistant


def activity_times(thread: dict) -> tuple[str | None, str | None, str | None]:
    path = thread.get("path")
    if not path:
        return None, None, None
    try:
        stat = Path(path).stat()
        return _times(str(path), stat.st_size, stat.st_mtime_ns)
    except OSError:
        return None, None, None


def owned_backing(thread: dict, saved: dict) -> bool:
    # Identity/provenance only. A title, prompt prefix or folder is never ownership.
    source = thread.get("threadSource") or thread.get("source")
    if str(thread.get("id") or "") in saved or source == "neyvia-native-runtime":
        return True
    from ..external_chat_inventory import _codex_is_runtime
    return bool(thread.get("path") and _codex_is_runtime(Path(thread["path"]), str(thread.get("id") or "")))


def backing_owners(root: Path | None) -> dict:
    if root is None:
        return {}
    from ..ui_command_bus import bus_for
    saved = dict(bus_for(root).get("nativeCodexThreads", {}) or {})
    database = Path(root) / ".agent_control" / "crashproof.sqlite3"
    if not database.is_file():
        return saved
    import sqlite3
    from contextlib import closing
    try:
        with closing(sqlite3.connect(database_address(database.resolve()), uri=True, timeout=.5)) as db:
            for thread, conversation in db.execute("SELECT backing_codex_thread_id, conversation_id "
                    "FROM conversation_turns WHERE backing_codex_thread_id IS NOT NULL"):
                saved.setdefault(thread, {"conversationId": conversation})
    except sqlite3.OperationalError as exc:
        if "no such column" in str(exc) or "no such table" in str(exc):
            # Codex can win the parallel first inventory read. Migrate before
            # returning so pre-tag backing threads never flash as extra chats.
            from ..neyvia_conversations import NeyviaConversationStore
            NeyviaConversationStore(root)
            return backing_owners(root)
    except sqlite3.Error:
        pass  # An unreadable store is not identity evidence.
    return saved
