"""The morning recap kept in memory, so a later chat recalls what Night Shift did while the owner was away.

``record_night`` builds the latest night's recap (nightshift_recap, from saved receipts only) and writes it as one
memory record through the memory ledger's public API (``neyvia_memory_tools.operate``): one in the owner's default
scope (the whole night) and one in each project folder a task worked in (that folder's tasks), so a chat opened in
that project recalls its own night. A record is keyed by the night (``Night Shift recap <date> (<night id>)``): the
same night written again is replayed when nothing changed and corrected (revision-checked) when it did, never
duplicated. Records are agent-written facts (provenance ``nightshift-recap:<night>``), recalled by cues such as
"night shift", "overnight", "last night" or "recap", by the task titles and by the files the night edited; they expire
after ``KEEP_DAYS`` so nights do not pile up. A memory the person taught under the same subject is theirs: it is
left alone and the refusal is reported.

It runs when the night goes quiet (``NightShift.finish_run``: nothing running and nothing armed is left), when the
owner presses Got it (``nightshift_recap.mark_seen``) and on request (``recap`` op ``remember``).
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

KEEP_DAYS = 30
MAX_SCOPES = 8
CONTENT_MAX = 2000
INTENT_CUES = ["night shift", "nightshift", "overnight", "last night", "recap", "while away"]


def _owner(service):
    return str(getattr(getattr(service, "backend", None), "username", "") or "").strip()


def _host_root(service) -> Path:
    return Path(getattr(getattr(service, "backend", None), "root", None) or service.root).resolve()


def _all_rows(recap):
    rows = [row for mission in recap.get("missions") or [] for row in mission["tasks"]] + list(recap.get("tasks") or [])
    return rows


def _label(recap):
    nights = recap.get("nights") or []
    when = nights[-1]["startedAt"] if nights else recap.get("since")
    try:
        day = datetime.fromisoformat(str(when).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except ValueError:
        day = str(when)[:10]
    return day, (nights[-1]["nightId"][:8] if nights else "window")


def _clip(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def content(recap, rows, where=None) -> str:
    """The memory text: counts, what was done with its proof, what needs the owner (with LAYA's reading), suggestions."""
    from .nightshift_recap import _clock
    day, label = _label(recap)
    done = [row for row in rows if row["status"] == "done"]
    review = [row for row in rows if row["status"] == "needs_review"]
    blocked = [row for row in rows if row["status"] == "blocked"]
    laya_ok = [row for row in done if (row.get("evidence") or {}).get("verifiedBy") == "laya"]
    head = (f"Night Shift recap for the night of {day} ({_clock(recap['since'])} to {_clock(recap.get('lastActivity') or recap['until'])}, night {label})"
            + (f" in {where}" if where else "") + f": {len(rows)} task{'s' if len(rows) != 1 else ''}, {len(done)} done"
            + (f" ({len(done) - len(laya_ok)} verified by their completion contracts, {len(laya_ok)} accepted by LAYA from the worker's report)" if done else "")
            + f", {len(review)} need review, {len(blocked)} blocked"
            + (f", {sum(row.get('capacityRetries') or 0 for row in rows)} capacity retries" if any(row.get("capacityRetries") for row in rows) else "") + ".")
    parts = [head]
    if done:
        parts.append("Done: " + "; ".join(_clip(row["title"], 80) + (" [" + str((row.get("evidence") or {}).get("type")) + "]" if row.get("evidence") else "")
                                          for row in done[:8]) + ("; …" if len(done) > 8 else "") + ".")
    needs = review + blocked
    if needs:
        parts.append("Needs the owner: " + "; ".join(
            _clip(row["title"], 60) + " — " + _clip(row.get("reason") or row["status"], 140)
            + (" (LAYA: " + str(row["laya"]["decision"]).replace("_", " ") + ")" if (row.get("laya") or {}).get("decision") else "")
            for row in needs[:6]) + ("; …" if len(needs) > 6 else "") + ".")
    if where is None:
        suggestions = recap.get("suggestions") or {}
        taken, held = suggestions.get("taken") or [], suggestions.get("held") or []
        if taken or held:
            parts.append("Suggestions: " + "; ".join(["took " + _clip(row["title"], 60) for row in taken[:4]] + ["held " + _clip(row["title"], 60) for row in held[:4]]) + ".")
    parts.append("Built from Night Shift's saved receipts; neyvia.nightshift.recap has the full report.")
    text = " ".join(parts)
    return text if len(text) <= CONTENT_MAX else text[:CONTENT_MAX - 1] + "…"


def _cues(rows, folder=None):
    titles = [_clip(row["title"], 150) for row in rows if str(row.get("title") or "").strip()]
    files = []
    for row in rows:
        for value in row.get("files") or []:
            path = str(value).replace("\\", "/")
            if folder and Path(value).is_absolute():
                try:
                    path = Path(value).resolve().relative_to(Path(folder).resolve()).as_posix()
                except ValueError:
                    continue
            if path and not PurePosixPath(path).is_absolute() and ".." not in path.split("/") and ":" not in path and len(path) <= 160:
                files.append(path)
    cues = {"intent": list(INTENT_CUES), "task": ["nightshift"]}
    if titles:
        cues["entities"] = list(dict.fromkeys(titles))[:12]
    if files:
        cues["files"] = list(dict.fromkeys(files))[:12]
    return cues


def _places(service, row) -> set[str]:
    """Where the model of the chat ran that did this task; empty when the receipt names none."""
    from .chat_reading import chat_named, ran
    name = chat_named(_host_root(service), str(row.get("sessionId") or ""))
    chat = {"session_id": name} if name else \
        {"app": str(row["harness"]), "models": [str(row["model"])] if row.get("model") else []} if row.get("harness") else {}
    return ran(_host_root(service), chat) if chat else set()


def _shareable(service, rows):
    """These tasks as the recap may tell them to later chats, and where their models ran. Of a task done by a model on
    this computer, or by one nobody can place, only its outcome is told: its words stay here."""
    from .chat_sharing import LOCAL, UNKNOWN
    out, found = [], set()
    for row in rows:
        ran = _places(service, row)
        if ran & {LOCAL, UNKNOWN}:
            out.append({**row, "title": "a task that stays on this computer", "reason": "", "files": []})
        else:
            out.append(row)
            found |= ran
    return out, found


def _write(service, owner, project, key, text, cues, label, places=()):
    from .cue_memory import CueMemoryStore, MemoryContext, MemoryRefusal
    from .chat_sharing import for_this_chat
    from .neyvia_memory_tools import operate
    if places:
        operate = for_this_chat(_host_root(service), operate, {"places": sorted(places)})
    context = MemoryContext(_host_root(service), owner, project, source_id="nightshift-recap:" + label, source_kind="agent",
                            provider_export_authorized=True)
    expires = (datetime.now(timezone.utc) + timedelta(days=KEEP_DAYS)).isoformat().replace("+00:00", "Z")
    body = {"key": key, "content": text, "kind": "fact", "cues": cues, "exportPolicy": "provider", "expiresAt": expires}
    try:
        existing = next((row for row in CueMemoryStore(context).snapshot(include_pending=True, limit=10000)["memories"]
                         if row["key"].casefold() == key.casefold()), None)
        if existing and existing["content"] == text and existing["cues"] == {field: [value.casefold() for value in values] for field, values in cues.items()}:
            return {"project": str(context.project_path), "id": existing["id"], "revision": existing["revision"], "op": "unchanged"}
        from .cue_memory import canonical
        request = "nightshift-recap:" + hashlib.sha256(canonical([key, text, cues, existing["revision"] if existing else 0, expires[:10]]).encode("utf-8")).hexdigest()[:24]
        if existing:
            result = operate(context, "correct", {**body, "id": existing["id"], "expectedRevision": existing["revision"], "requestId": request})
            op = "corrected"
        else:
            result = operate(context, "remember", {**body, "requestId": request})
            op = "remembered"
        row = result["memory"]
        return {"project": str(context.project_path), "id": row["id"], "revision": row["revision"], "status": row["status"], "op": op}
    except MemoryRefusal as exc:
        return {"project": str(context.project_path), "op": "refused", "code": exc.code, "error": str(exc)}


def remember(service, recap) -> dict:
    """Write ``recap`` (one night's) to memory: the owner's default scope, then each task folder. See the module text."""
    owner = _owner(service)
    if not owner:
        return {"written": [], "skipped": "No PC owner is known to keep the recap for"}
    rows = _all_rows(recap)
    counts = recap.get("counts") or {}
    if not rows and not counts.get("suggestionsTaken") and not counts.get("suggestionsHeld"):
        return {"written": [], "skipped": "Nothing ran in this night"}
    day, label = _label(recap)
    key = f"Night Shift recap {day} ({label})"
    root = _host_root(service)
    told, places = _shareable(service, rows)
    written = [_write(service, owner, root, key, content(recap, told), _cues(told), label, places)]
    folders = {}
    for row in rows:
        folder = row.get("folder")
        if folder and Path(folder).is_dir() and Path(folder).resolve() != root:
            folders.setdefault(str(Path(folder).resolve()), []).append(row)
    for folder, mine in list(folders.items())[:MAX_SCOPES]:
        mine, places = _shareable(service, mine)
        written.append(_write(service, owner, Path(folder), key, content(recap, mine, Path(folder).name), _cues(mine, folder), label, places))
    return {"key": key, "night": label, "written": written}


def record_night(service) -> dict:
    """Keep the latest night's recap in memory (built with transcripts, so edited files become recall cues)."""
    from .nightshift_recap import build
    try:
        return remember(service, build(service, {"scope": "latest-night"}))
    except Exception as exc:  # noqa: BLE001 - memory is a record of the night, never a reason a Got it or a finish fails
        import logging
        logging.getLogger(__name__).warning("Night Shift could not keep the recap in memory: %s", exc)
        return {"written": [], "error": type(exc).__name__ + ": " + str(exc)[:200]}
