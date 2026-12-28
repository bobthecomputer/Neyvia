"""Favourite system prompts: save a Chat prompt under a name, find it again, switch to it in one click.

The favourites live next to the prompt library (``prompt_favourites.json`` beside ``agent_prompts.json``), so the
PC service, the desktop app and Claude Code (through the ``neyvia.system_prompts.*`` tools) see the same list.
Using a favourite writes it as the Chat prompt for every model (the prompt library's global chat role), which is
what Neyvia's own chats send as their system prompt; the prompt it replaces is kept in a short history so nothing
the owner wrote is lost. Suggestions are prompts the owner wrote before (the current Chat prompt, the replaced
ones, and the desktop app's own older prompt file) that are not favourites yet: they are shown to star, never
saved on their own.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agent_prompt_library import (DEFAULT_COMMON, DEFAULT_ROLES, ROLES, _cross_process_lock, _library_path,
                                   _read_raw, load_prompt_library, reset_prompt_library, save_prompt_library)

SCHEMA = "neyvia.prompt_favourites.v1"
FILE_NAME = "prompt_favourites.json"
MAX_TEXT = 100_000
MAX_NAME = 80
MAX_ITEMS = 200
MAX_HISTORY = 20
PREVIEW = 160
_LOCK = threading.RLock()

TEXT = {"type": "string"}
DEFINITIONS = [
    ("system_prompts.list", "List the owner's favourite system prompts (name, preview, size, which one Neyvia's chats use now) "
                            "and prompts they wrote before that are not favourites yet. query filters by words in the name or text.",
     {"query": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": MAX_ITEMS}}, []),
    ("system_prompts.read", "Read one favourite's or suggestion's full text by id; exists is false for one that is gone.", {"id": TEXT}, ["id"]),
    ("system_prompts.save", "Star a system prompt under a name: pass text, or current=true for the Chat prompt in use, or "
                            "the id of a suggestion. Passing a favourite's id renames it (and replaces its text when text is given).",
     {"name": {"type": "string", "maxLength": MAX_NAME}, "text": {"type": "string", "maxLength": MAX_TEXT}, "id": TEXT,
      "current": {"type": "boolean"}}, ["name"]),
    ("system_prompts.use", "Make a favourite the Chat prompt for Neyvia's chats from their next message (all models); "
                           "default=true goes back to Neyvia's own prompt. Only on the owner's ask.",
     {"id": TEXT, "default": {"type": "boolean"}}, []),
    ("system_prompts.remove", "Delete a favourite by id, or hide a suggestion by id. Only on the owner's ask.", {"id": TEXT}, ["id"]),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean(text: Any) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")


def store_path(root: Path) -> Path:
    return _library_path(Path(root)).with_name(FILE_NAME)


def _empty() -> dict[str, Any]:
    return {"schema": SCHEMA, "revision": 0, "items": [], "history": [], "dismissed": []}


def _load(root: Path) -> dict[str, Any]:
    from .state_recovery import read_saved
    try:
        data = read_saved(store_path(root), root, "Your saved prompts could not be read, so the list starts empty. The damaged file is kept, and your "
                          "prompts may still be readable in it.", instead=_empty())
    except OSError as exc:
        raise ValueError("Your saved prompts can't be opened right now. Try again in a moment.") from exc
    if data is None:
        return _empty()
    if data.get("schema") != SCHEMA:
        raise ValueError("Your saved prompts were written by another version of Neyvia, so this one leaves them as they are. Update Neyvia to see them")
    return {**_empty(), **data}


def _write(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    path = store_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**data, "schema": SCHEMA, "revision": int(data.get("revision") or 0) + 1, "updatedAt": _now()}
    fd, temp = tempfile.mkstemp(prefix="prompt-favourites-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        from .durability import _replace_complete_file
        _replace_complete_file(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return data


def _change(root: Path, edit) -> Any:
    """Read, edit and write the store under the same locks the prompt library uses across processes."""
    with _LOCK, _cross_process_lock(store_path(root)):
        data = _load(root)
        result = edit(data)
        _write(root, data)
        return result


def guess_name(text: str) -> str:
    """A short name for a prompt with none: its <name> tag, who it says the model is, its first heading or first line."""
    for pattern in (r"<name>\s*([^<\n]{1,40}?)\s*</name>", r"\bYou are ([A-Z][\w-]{1,30})", r"(?m)^#{1,3}\s+(.{1,48})$"):
        found = re.search(pattern, text)
        if found:
            return found.group(1).strip()
    for line in text.splitlines():
        line = re.sub(r"[<>#*_`\-=\[\]]+", " ", line).strip()
        if len(line) >= 3:
            return line[:40].strip()
    return "Untitled prompt"


def _preview(text: str) -> str:
    return " ".join(text.split())[:PREVIEW]


def _chat_now(root: Path) -> tuple[str, bool, int]:
    """The global Chat prompt: its text, whether the owner wrote it (not Neyvia's default) and the library revision."""
    raw = _read_raw(Path(root)) or {}
    text = _clean(((raw.get("roles") or {}).get("chat") or {}).get("instructions") or "")
    library = load_prompt_library(Path(root))
    authored = bool(text) and text != DEFAULT_ROLES["chat"]
    return (text if authored else DEFAULT_ROLES["chat"]), authored, int(library["revision"])


def agent_addition(root: Path | str | None, runtime: str | None = None) -> str:
    """The Chat prompt Claude Code and Codex chats add on top of their own instructions: the owner's chosen prompt,
    or "" while Neyvia's default is chosen (those agents then keep only their own prompt). A Chat prompt scoped to the
    agent's runtime (scope "runtime:claude-code", the same library the Native agent reads) wins over the global one,
    so a prompt written for one model need not reach another that refuses it (7 Nov: Opus refused a DeepSeek persona).
    Never raises: a turn must start even when the prompt library can't be read."""
    if not root:
        return ""
    try:
        if runtime:
            from .agent_prompt_library import _resolve_prompt
            text, scope = _resolve_prompt(_read_raw(Path(root)) or {}, "chat", runtime=runtime)
            if scope != "global":
                text = _clean(text)
                return "" if text == DEFAULT_ROLES["chat"] else text
        text, authored, _ = _chat_now(Path(root))
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    return text if authored else ""


def agent_addition_file(root: Path | str, text: str) -> Path:
    """Write text for --append-system-prompt-file (a Windows command line caps at 32,767 characters, a saved
    prompt may be 100,000). Named by content, so every turn with the same prompt reuses one file."""
    folder = Path(root) / ".agent_control" / "system-prompts" / "agent-addition"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_hash(text)[:16]}.txt"
    if not path.is_file():
        handle, temp = tempfile.mkstemp(dir=folder, suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.replace(temp, path)
    return path


def _desktop_files(root: Path) -> list[Path]:
    """The desktop app's own prompt file and its backups, which held the owner's prompts before it used the PC service."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    base = Path(appdata) / "com.neyvia.desktop"
    files = [base / "agent_prompts.json", *sorted((base / "backups").glob("*/agent_prompts.json"), reverse=True)]
    current = _library_path(Path(root)).resolve()
    return [path for path in files if path.is_file() and path.resolve() != current]


def _authored_texts(raw: dict[str, Any]) -> list[tuple[str, str]]:
    """(role, text) for every prompt in a library file that the owner wrote, scoped ones included."""
    found = []
    common = _clean((raw.get("common") or {}).get("instructions"))
    if common and common != DEFAULT_COMMON:
        found.append(("shared", common))
    for role, value in (raw.get("roles") or {}).items():
        text = _clean((value or {}).get("instructions") if isinstance(value, dict) else "")
        if role in ROLES and text and text != DEFAULT_ROLES[role]:
            found.append((role, text))
    for scope in (raw.get("scopes") or {}).values():
        for role, value in ((scope or {}).get("roles") or {}).items():
            text = _clean((value or {}).get("instructions") if isinstance(value, dict) else "")
            if text:
                found.append((role, text))
    return found


def _when(stamp: Any) -> str:
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return f"{moment.day} {moment.strftime('%b %Y')}"


def _past_prompts(root: Path, data: dict[str, Any]) -> list[dict[str, Any]]:
    """Prompts the owner wrote before, newest first, one per text: the Chat prompt in use, replaced ones, the desktop app's."""
    rows: list[dict[str, Any]] = []
    text, authored, _ = _chat_now(root)
    if authored:
        rows.append({"text": text, "foundIn": "The Chat prompt in use now", "at": (_read_raw(Path(root)) or {}).get("updatedAt")})
    for entry in data.get("history") or []:
        rows.append({"text": _clean(entry.get("text")), "foundIn": f"Your Chat prompt until {_when(entry.get('replacedAt'))}".strip(),
                     "at": entry.get("replacedAt")})
    for path in _desktop_files(root):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        saved = _when(raw.get("updatedAt"))
        where = "the desktop app's " + ("backup" if path.parent.parent.name == "backups" else "own file")
        for role, found in _authored_texts(raw if isinstance(raw, dict) else {}):
            kind = "Saved" if role == "chat" else f"{role.capitalize()} prompt saved"
            rows.append({"text": found, "foundIn": f"{kind}{' ' + saved if saved else ''} in {where}", "at": raw.get("updatedAt")})
    known = {item.get("hash") for item in data.get("items") or []} | set(data.get("dismissed") or [])
    seen: set[str] = set()
    out = []
    for row in rows:
        digest = _hash(row["text"])
        if not row["text"].strip() or digest in known or digest in seen:
            continue
        seen.add(digest)
        out.append({"id": "past-" + digest[:16], "hash": digest, "name": guess_name(row["text"]), "preview": _preview(row["text"]),
                    "chars": len(row["text"]), "foundIn": row["foundIn"], "at": row.get("at"), "text": row["text"]})
    return out


def _public(item: dict[str, Any], active_hash: str) -> dict[str, Any]:
    text = _clean(item.get("text"))
    return {"id": item["id"], "name": item["name"], "preview": _preview(text), "chars": len(text), "hash": item["hash"],
            "uses": int(item.get("uses") or 0), "lastUsedAt": item.get("lastUsedAt"), "createdAt": item.get("createdAt"),
            "inUse": item["hash"] == active_hash}


def _matches(query: str, *fields: str) -> bool:
    words = query.casefold().split()
    haystack = " ".join(fields).casefold()
    return all(word in haystack for word in words)


def favourites(root: Path, query: str = "", limit: int = 50) -> dict[str, Any]:
    data = _load(root)
    text, authored, revision = _chat_now(root)
    active_hash = _hash(text)
    items = [item for item in data["items"] if _matches(query, item.get("name", ""), item.get("text", ""))]
    query_words = query.casefold().split()
    items.sort(key=lambda item: (not (query_words and all(w in item["name"].casefold() for w in query_words)),
                                 -(datetime.fromisoformat(item["lastUsedAt"]).timestamp() if item.get("lastUsedAt") else 0),
                                 item["name"].casefold()))
    favourite = next((item for item in data["items"] if item["hash"] == active_hash), None)
    suggestions = [{key: value for key, value in row.items() if key != "text"} for row in _past_prompts(root, data)
                   if _matches(query, row["name"], row["text"])]
    return {
        "ok": True,
        "revision": data["revision"],
        "items": [_public(item, active_hash) for item in items[:limit]],
        "total": len(data["items"]),
        "active": {"kind": "favourite" if favourite else ("own" if authored else "default"),
                   "id": favourite["id"] if favourite else None,
                   "name": favourite["name"] if favourite else ("Your own prompt" if authored else "Neyvia's default"),
                   "preview": _preview(text), "chars": len(text), "hash": active_hash, "libraryRevision": revision},
        "suggestions": suggestions[:10],
        "store": str(store_path(root)),
    }


def read(root: Path, identity: str) -> dict[str, Any]:
    """One favourite or suggestion with its full text; ``exists`` is false for an id that is gone (removed or hidden)."""
    data = _load(root)
    for item in data["items"]:
        if item["id"] == identity:
            return {"ok": True, "exists": True, "id": item["id"], "name": item["name"], "text": item["text"], "kind": "favourite"}
    for row in _past_prompts(root, data):
        if row["id"] == identity:
            return {"ok": True, "exists": True, "id": row["id"], "name": row["name"], "text": row["text"], "kind": "suggestion",
                    "foundIn": row["foundIn"]}
    return {"ok": True, "exists": False, "id": identity}


def _text_of(root: Path, identity: str) -> str:
    found = read(root, identity)
    if not found["exists"]:
        raise ValueError("No saved prompt has that id")
    return found["text"]


def _valid_name(name: Any) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("Give the prompt a name")
    if len(name) > MAX_NAME:
        raise ValueError(f"Names are at most {MAX_NAME} characters")
    return name


def _valid_text(text: Any) -> str:
    text = _clean(text)
    if not text.strip():
        raise ValueError("The prompt is empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"A prompt is at most {MAX_TEXT:,} characters; this one has {len(text):,}")
    return text


def save(root: Path, name: Any, text: Any = None, identity: str | None = None, current: bool = False) -> dict[str, Any]:
    name = _valid_name(name)
    source = "typed"
    if current:
        text, authored, _ = _chat_now(root)
        source = "chat prompt" if authored else "Neyvia's default"
    elif identity and str(identity).startswith("past-"):
        text = _text_of(root, str(identity))
        source = "earlier prompt"
    new_text = _valid_text(text) if text is not None else None

    def edit(data):
        items = data["items"]
        if identity and not str(identity).startswith("past-"):
            item = next((row for row in items if row["id"] == identity), None)
            if item is None:
                raise ValueError("No favourite has that id")
            item["name"] = name
            if new_text is not None:
                item.update(text=new_text, hash=_hash(new_text))
            item["updatedAt"] = _now()
            return item
        if new_text is None:
            raise ValueError("Pass the prompt's text, current=true, or a suggestion's id")
        digest = _hash(new_text)
        item = next((row for row in items if row["hash"] == digest), None)
        if item is not None:  # the same text starred twice keeps one favourite, under the newer name
            item.update(name=name, updatedAt=_now())
            return item
        if len(items) >= MAX_ITEMS:
            raise ValueError(f"You have {MAX_ITEMS} favourites; remove one first")
        item = {"id": "fav-" + digest[:12], "name": name, "text": new_text, "hash": digest, "source": source,
                "createdAt": _now(), "updatedAt": _now(), "lastUsedAt": None, "uses": 0}
        items.append(item)
        data["dismissed"] = [value for value in data.get("dismissed") or [] if value != digest]
        return item

    item = _change(root, edit)
    return {"ok": True, "saved": {"id": item["id"], "name": item["name"], "chars": len(item["text"])}, **favourites(root)}


def use(root: Path, identity: str | None = None, default: bool = False) -> dict[str, Any]:
    """Write a favourite (or Neyvia's default) as the global Chat prompt; the replaced own prompt goes to the history."""
    data = _load(root)
    if default:
        target, item = DEFAULT_ROLES["chat"], None
    else:
        item = next((row for row in data["items"] if row["id"] == identity), None)
        if item is None:
            raise ValueError("No favourite has that id")
        target = _valid_text(item["text"])
    before, authored, revision = _chat_now(root)
    if before != target:
        if default:
            reset_prompt_library(Path(root), "chat", revision)
        else:
            library = load_prompt_library(Path(root))
            save_prompt_library(Path(root), {"expectedRevision": library["revision"], "roles": {"chat": {"instructions": target}}})

    def edit(store):
        if authored and before != target:
            history = [row for row in store.get("history") or [] if row.get("hash") != _hash(before)]
            store["history"] = [{"text": before, "hash": _hash(before), "replacedAt": _now()}, *history][:MAX_HISTORY]
        if item is not None:
            for row in store["items"]:
                if row["id"] == item["id"]:
                    row["uses"] = int(row.get("uses") or 0) + 1
                    row["lastUsedAt"] = _now()

    _change(root, edit)
    return {"ok": True, "applied": "default" if default else item["id"], **favourites(root)}


def remove(root: Path, identity: str) -> dict[str, Any]:
    identity = str(identity or "")
    if identity.startswith("past-"):
        row = next((row for row in _past_prompts(root, _load(root)) if row["id"] == identity), None)
        if row is None:
            raise ValueError("No suggestion has that id")
        _change(root, lambda data: data.__setitem__("dismissed", [*(data.get("dismissed") or []), row["hash"]][-500:]))
        return {"ok": True, "removed": identity, "hidden": True, **favourites(root)}

    def edit(data):
        kept = [row for row in data["items"] if row["id"] != identity]
        if len(kept) == len(data["items"]):
            raise ValueError("No favourite has that id")
        data["items"] = kept

    _change(root, edit)
    return {"ok": True, "removed": identity, **favourites(root)}


def call(workspace, name: str, args: dict[str, Any]) -> dict[str, Any]:
    root = Path(workspace.bus.root)
    if name == "system_prompts.list":
        return favourites(root, str(args.get("query") or ""), max(1, min(int(args.get("limit") or 50), MAX_ITEMS)))
    if name == "system_prompts.read":
        return read(root, str(args.get("id") or ""))
    if name == "system_prompts.save":
        return save(root, args.get("name"), args.get("text"), args.get("id"), bool(args.get("current")))
    if name == "system_prompts.use":
        return use(root, args.get("id"), bool(args.get("default")))
    if name == "system_prompts.remove":
        return remove(root, str(args.get("id") or ""))
    raise ValueError("Unknown system prompt action")
