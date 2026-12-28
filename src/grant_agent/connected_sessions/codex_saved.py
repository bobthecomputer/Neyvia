"""Read a saved Codex chat without opening the program or going online.

The broker lends this reader only to history requests. It has no transport,
writer, account, model selection or takeover operations.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..connected_chat_media import MAX_MEDIA_BYTES, shows_by_itself
from ..external_chat_inventory import _codex_index_names, _codex_rollout_id
from .codex_activity import backing_owners
from .codex_items import (first_user_text_from_rollout, full_tool_output, media_refs_of_item, media_token,
                          strip_extended_prefix, summarize_thread)
from .codex_rollout import MAX_RECORD_BYTES, RolloutReader, RolloutUnavailable, UNAVAILABLE, open_rollout
from .codex_rpc import CodexError
from .model import ContextUsage, Item, ItemsPage, TRANSCRIPT_UNAVAILABLE
from .plan import latest_plan

_FOLDERS = ("sessions", "archived_sessions", "sessions-archive")
_REASON = "Codex is not installed on this computer. Set it up in Settings, Connections."


def history_folders():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
    return [home / name for name in _FOLDERS]


def _safe_file(path: Path, folder: Path) -> bool:
    # A moved file is rediscovered on the next list. Never follow a link to a
    # different folder or use a file supplied by the browser.
    return path.is_file() and path.is_relative_to(folder) and path.resolve() == path


class _SavedRollouts(RolloutReader):
    @staticmethod
    def resolve(filename, thread_id=None):
        path = Path(filename)
        if _codex_rollout_id(path.name) != thread_id or not any(_safe_file(path, f) for f in history_folders()):
            raise RolloutUnavailable(UNAVAILABLE)
        return path

    @staticmethod
    def decode_limit():
        # No app-server to restore a reduced inline picture. Decode only the
        # requested records, within the same byte ceiling as serving the file.
        return MAX_RECORD_BYTES + (MAX_MEDIA_BYTES * 4 // 3)


class _MessageRollouts(_SavedRollouts):
    """Older Codex versions wrote messages without item_completed events.

    Use the same offset index and paging. Never add duplicate messages from
    the response stream when a chat has a completed-item history.
    """
    indexed_words = (b"response_item",)

    @staticmethod
    def event(row, offset):
        data = row.get("payload")
        if row.get("type") != "response_item" or not isinstance(data, dict) or data.get("type") != "message":
            return {}
        role = data.get("role")
        if role not in ("user", "assistant") or data.get("channel") not in (None, "", "final", "commentary", "complete"):
            return {}
        content = data.get("content")
        if not isinstance(content, list):
            return {}
        parts = []
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") in ("text", "input_text", "output_text") and isinstance(part.get("text"), str):
                text = part["text"]
                if role == "user" and text.lstrip().startswith(("# AGENTS.md instructions", "<environment_context>")):
                    continue
                parts.append({"type": "text", "text": text})
            elif role == "user" and part.get("type") == "input_image":
                parts.append({"type": "image", "image_url": part.get("image_url")})
        if not parts:
            return {}
        key = f"saved-{offset}"
        item = {"type": "UserMessage" if role == "user" else "AgentMessage", "id": key, "content": parts}
        return {"type": "event_msg", "timestamp": row.get("timestamp"),
                "payload": {"type": "item_completed", "turn_id": key, "item": item}}


class SavedHistory:
    app = "codex"

    def __init__(self, adapter, *, local_only=False):
        self.adapter = adapter
        self.local_only = local_only
        self.rollouts = _SavedRollouts()
        self.messages = _MessageRollouts()

    def _thread(self, path, folder, thread_id, names):
        if not _safe_file(path, folder):
            raise FileNotFoundError
        with open_rollout(path) as stream:
            header = json.loads(stream.readline(1024 * 1024 + 1))
        meta = header.get("payload") if isinstance(header, dict) and header.get("type") == "session_meta" else None
        if not isinstance(meta, dict) or meta.get("id") != thread_id or meta.get("thread_source") == "neyvia-native-runtime":
            raise FileNotFoundError
        title = names.get(thread_id) or first_user_text_from_rollout(path)
        return {"id": thread_id, "name": title, "path": str(path), "updatedAt": path.stat().st_mtime,
                "source": meta.get("source"), "cwd": strip_extended_prefix(meta.get("cwd")) or None,
                "archived": folder.name != "sessions"}

    def _catalog(self):
        folders = history_folders()
        index = folders[0].parent / "session_index.jsonl"
        names = _codex_index_names(index) if _safe_file(index, index.parent) else {}
        owned = backing_owners(self.adapter.state_root)
        result = {}
        for folder in folders:
            if not folder.is_dir() or folder.resolve() != folder:
                continue
            for path in folder.rglob("*.jsonl"):
                thread_id = _codex_rollout_id(path.name)
                if not thread_id or thread_id in owned or thread_id in result:
                    continue
                try:
                    result[thread_id] = self._thread(path, folder, thread_id, names)
                except (OSError, ValueError, TypeError):
                    continue  # one incomplete header cannot hide another chat
        return result

    def _threads(self):
        return self.adapter._cached("saved-history", 5.0, self._catalog)

    def _locate(self, session_id):
        thread_id = self.adapter._thread_id(session_id)
        thread = self._threads().get(thread_id)
        if not thread or thread_id in backing_owners(self.adapter.state_root):
            raise FileNotFoundError
        # Recheck the file and immutable header even within the list cache.
        path = Path(thread["path"])
        for folder in history_folders():
            if path.is_relative_to(folder):
                try:
                    return self._thread(path, folder, thread_id, {thread_id: thread["name"]})
                except (ValueError, TypeError) as exc:
                    raise FileNotFoundError from exc
        raise FileNotFoundError

    def _summary(self, thread):
        reason = self.adapter.local_only_reason if self.local_only else _REASON
        row = summarize_thread(thread, device=self.adapter._device(), projects=[], available=False, reason=reason,
                               archived=thread["archived"], status="idle")
        row.capabilities.setup_connection = not self.local_only
        return row

    def list_sessions(self, *, include_archived=False):
        rows = [self._summary(t) for t in self._threads().values() if include_archived or not t["archived"]]
        return sorted(rows, key=lambda row: row.updated_at or "", reverse=True)

    def refresh_summary(self, session_id):
        return self._summary(self._locate(session_id))

    def options(self, session_id):
        self._locate(session_id)
        return {"readOnly": True, "models": [], "permissionModes": [], "transports": [],
                "skills": [], "mcpServers": [], "plugins": [],
                "auth": {"kind": "unknown", "label": "Local-only is on" if self.local_only else "Codex is not installed"}}

    def _turns(self, thread):
        path, identity = thread["path"], thread["id"]
        return self.rollouts.turns(path, identity) or self.messages.turns(path, identity)

    def read(self, session_id, *, cursor=None, before_seq=None, limit=200):
        from .codex import _TurnIndex
        thread = self._locate(session_id)
        summary = self._summary(thread)
        stop = int(cursor[3:]) if cursor and re.fullmatch(r"t2:[0-9]{1,10}", cursor) else None
        turns = self._turns(thread)
        if not turns:
            warning = "No readable messages were found in this saved Codex chat. Try opening it in Codex."
            return ItemsPage(session=summary, context=ContextUsage(), items=[
                Item(TRANSCRIPT_UNAVAILABLE, 0, "notice", None, {"text": warning, "level": "warning"})])
        items, more, newest = self.adapter._read_turns(
            thread["id"], thread["cwd"], limit, before_seq, stop, _TurnIndex(list(turns)),
            rollouts=turns, saved_only=True)
        return ItemsPage(session=summary, items=items, context=ContextUsage(), cursor=f"t2:{newest}",
                         has_earlier=more and stop is None, plan=latest_plan(items))

    def tool_output(self, session_id, item_id):
        item = self._turns(self._locate(session_id)).find(item_id)
        return full_tool_output(item) if item else None

    def read_media(self, session_id, media_id):
        from .codex import _load_media
        if not re.fullmatch(r"[0-9a-f]{64}", str(media_id or "")):
            raise CodexError("invalid_media", "Invalid media id.")
        thread = self._locate(session_id)
        folder = thread["cwd"]
        turns = self._turns(thread)
        for turn_id in reversed(list(turns)):
            for item in reversed(turns[turn_id]["items"]):
                for ref in media_refs_of_item(item):
                    if media_token(ref) != media_id:
                        continue
                    if ref.startswith("data:") or shows_by_itself(ref, folder):
                        return _load_media(ref, lambda: [folder] if folder else [], named_only=True)
        raise CodexError("media_not_found", "That image is not in this saved chat.")
