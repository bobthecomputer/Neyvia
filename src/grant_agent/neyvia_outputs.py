"""Published outputs share the workspace bus, durable identity and guarded previews.

Publishing registers bytes already on disk; opening verifies those same bytes.
No output is executed and no arbitrary URL is fetched. Events and rows commit
together so an interrupted process cannot publish a notification without its row.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import uuid
from pathlib import Path

from .ui_command_bus import now

KINDS = ["file", "diff", "image", "report", "receipt"]
TEXT = {"type": "string"}
DEFINITIONS = [
    ("artifact.publish", "Register an existing output with hash and provenance in the shared Outputs panel. Reuse requestId for retries; changed bytes produce a new version.",
     {"path": TEXT, "kind": {"type": "string", "enum": KINDS}, "title": TEXT,
      "sessionId": TEXT, "runId": TEXT, "requestId": TEXT, "metadata": {"type": "object"}}, ["path"]),
    ("artifact.list", "Read published outputs, newest first, with optional kind/session/run filters and pagination.",
     {"kind": {"type": "string", "enum": KINDS}, "sessionId": TEXT, "runId": TEXT,
      "limit": {"type": "integer", "minimum": 1, "maximum": 200}, "offset": {"type": "integer", "minimum": 0}}, []),
    ("artifact.get", "Read a publication and check whether its exact bytes are still available.", {"id": TEXT}, ["id"]),
    ("artifact.open", "Verify published bytes, then open the existing guarded artifact/diff/file pane. Refuses changed or missing bytes.", {"id": TEXT}, ["id"]),
]
COMMANDS = {"artifact_" + op + "_command": "artifact." + op for op in ("publish", "list", "get", "open")}
COMMANDS["app_open_command"] = "app.open"


def failure(status, message):
    return {"ok": False, "status": status, "error": message}


def _text(args, key, limit=1000):
    value = args.get(key, "")
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{key} must be text of at most {limit} characters")
    return value.strip()


def _path(service, value):
    from .neyvia_files_tools import guard
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = service.bus.root / path
    # Same real-path guard as Files; resolve before touching any bytes.
    resolved = path.resolve()
    protected = Path.home() / "Projects/Neyvia-next"
    if resolved == protected or protected in resolved.parents:
        raise ValueError("The shared Neyvia-next tree is protected")
    return guard(service.bus.root, str(resolved))


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    current = path.stat()
    if (stat.st_size, stat.st_mtime_ns, stat.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino) or (
            after.st_size, after.st_mtime_ns, after.st_ino) != (current.st_size, current.st_mtime_ns, current.st_ino):
        raise ValueError("The output changed while reading it; retry after the writer finishes")
    return digest.hexdigest(), stat.st_size


def _tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS published_outputs (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, path TEXT NOT NULL, kind TEXT NOT NULL, session_id TEXT NOT NULL, run_id TEXT NOT NULL, row_json TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS published_outputs_path ON published_outputs(path)")
    db.execute("CREATE TABLE IF NOT EXISTS output_requests (id TEXT PRIMARY KEY, intent TEXT NOT NULL, output_id TEXT NOT NULL)")


CHANGE_JUDGE = "changed-output"  # outputs.cl overview judge this verdict answers (kind laya, verdict path)
CHANGE_TASK = "outputs-changed"
CHANGE_QUESTION = "A published file changed. Is the new version an intended output?"
CHANGE_OPTION = {"keep": "publish-new-version", "hold": "inspect-writer"}


def _held_base(previous_id):
    return {"judge": CHANGE_JUDGE, "by": "laya", "previousId": previous_id, "at": now()}


def judge_change(service, previous, current, *, triage=None):
    """LAYA's verdict on a republished output whose bytes changed: keep (an intended new version) or hold for the owner.

    Only a confident, valid LAYA answer decides (route "laya"); a confident hold means the owner inspects the writer
    (option inspect-writer), and an unsure or unavailable LAYA holds it for the owner with no option chosen."""
    def facts(row):
        return {key: row.get(key) for key in ("title", "mediaType", "size", "sha256", "createdAt", "sessionId", "runId", "metadata")}
    context = {"path": current["path"], "name": current["name"], "kind": current["kind"], "previous": facts(previous),
               "current": facts(current), "sizeDelta": int(current.get("size") or 0) - int(previous.get("size") or 0),
               "titleChanged": previous.get("title") != current.get("title"), "retryKeyed": current.get("requestId", False)}
    try:
        if triage is None:
            from .laya_service import triage
        answer = triage(service.bus.root, CHANGE_TASK, CHANGE_QUESTION, ["keep", "hold"], context=context, path="outputs.changed")
    except Exception as exc:  # noqa: BLE001 - LAYA never blocks a publish; it just doesn't keep the change
        answer = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
    route, decision, confidence = answer.get("route") or "unavailable", answer.get("decision"), answer.get("confidence")
    confidence = round(float(confidence), 4) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None
    verdict = {**_held_base(previous["id"]), "previousSha256": previous.get("sha256"), "route": route, "confidence": confidence}
    if route == "laya" and decision in CHANGE_OPTION:
        return {**verdict, "decision": decision, "option": CHANGE_OPTION[decision], "heldFor": None if decision == "keep" else "owner",
                "reason": "LAYA " + ("kept the new version" if decision == "keep" else "held the change for the owner") + " with confidence " + str(confidence)}
    return {**verdict, "decision": "hold", "option": None, "heldFor": "owner",
            "reason": "LAYA was not confident (" + route + "); held for the owner"}


METADATA_LIMIT = 16384  # bytes of metadata kept on the output row itself
FIRST_KEYS = ("source", "kind", "soundState", "soundNote", "ears", "onPurpose", "soundUse", "sfxEvents")


def fit_metadata(service, metadata):
    """Metadata over 16 KB never fails a publication (21 Nov: a trailer's MP4 could not be registered).

    The whole object is saved beside the workspace state as JSON (named by its SHA-256) and the row keeps what fits:
    the keys readers filter on first (source, soundState, the ears verdict), then the smallest ones, plus
    metadataFile / metadataBytes / metadataSha256 and the names of the keys that only the file holds.
    """
    encoded = json.dumps(metadata, sort_keys=True, allow_nan=False).encode()
    if len(encoded) <= METADATA_LIMIT:
        return metadata
    from .durability import atomic_write_json
    key = hashlib.sha256(encoded).hexdigest()
    target = Path(service.bus.root) / ".agent_control/outputs/metadata" / (key + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target, metadata)
    kept, used, budget = {}, 0, METADATA_LIMIT - 2048  # room for the reference fields below
    order = [k for k in FIRST_KEYS if k in metadata] + sorted(
        (k for k in metadata if k not in FIRST_KEYS), key=lambda k: (len(json.dumps(metadata[k], sort_keys=True)), k))
    for name in order:
        size = len(json.dumps({name: metadata[name]}, sort_keys=True).encode())
        if used + size <= budget:
            kept[name] = metadata[name]
            used += size
    trimmed = sorted(set(metadata) - set(kept))
    kept.update(metadataFile=str(target), metadataBytes=len(encoded), metadataSha256=key, metadataTrimmed=trimmed[:50])
    return kept


def caller_chat():
    """The full chat id of the Neyvia-started Claude Code chat making this call, or "". Its plugin names itself "mcp-<pid>"
    and the mod host resolves the run's chat into CALLER_CHAT; a publish without a sessionId belongs on that chat's
    Outputs card (11 Dec: a chat's published door material and fire flipbook were listed under no chat)."""
    from .chat_work import CALLER_CHAT
    raw = str(CALLER_CHAT.get() or "")
    if not raw or raw.startswith("external:"):
        return raw
    try:
        from .connected_sessions.claude_items import session_identity
        return session_identity(raw)
    except Exception:  # noqa: BLE001 - an unknown host names no chat; the output stays unscoped
        return ""


def publish(service, args):
    path_text = _text(args, "path", 32768)
    if not path_text:
        raise ValueError("Give a path to an existing output")
    path = _path(service, path_text)
    if not path.is_file():
        return failure("missing", "That output file does not exist")
    from .sfx_review import listen_output
    args = listen_output(path, args)
    digest, size = _digest(path)
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    kind = args.get("kind") or ("image" if media.startswith("image/") else "diff" if path.suffix.lower() in {".diff", ".patch"} else "file")
    if kind not in KINDS:
        raise ValueError("Choose file, diff, image, report or receipt")
    title = _text(args, "title", 300) or path.name
    session, run = _text(args, "sessionId") or caller_chat(), _text(args, "runId")
    request = _text(args, "requestId", 200)
    metadata = args.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")
    metadata = fit_metadata(service, metadata)
    fingerprint = hashlib.sha256(json.dumps([os.path.normcase(str(path)), digest, kind, session, run]).encode()).hexdigest()
    intent = hashlib.sha256(json.dumps([fingerprint, title, metadata], sort_keys=True, allow_nan=False).encode()).hexdigest()
    # Republishing a path whose bytes changed: LAYA judges the change before the new version is written, outside the
    # write transaction, and the verdict is recorded on the new version (keep, or hold for the owner).
    verdict = None
    with service.bus.connect() as db:
        _tables(db)
        known = db.execute("SELECT 1 FROM published_outputs WHERE fingerprint=?", (fingerprint,)).fetchone()
        prior = None if known else db.execute(
            "SELECT row_json FROM published_outputs WHERE path=? AND kind=? AND session_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",
            (str(path), kind, session, run)).fetchone()
    if prior:
        prior = json.loads(prior[0])
        if prior.get("sha256") != digest:
            verdict = judge_change(service, prior, {"path": str(path), "name": path.name, "kind": kind, "title": title, "mediaType": media,
                                                    "size": size, "sha256": digest, "sessionId": session, "runId": run, "metadata": metadata,
                                                    "requestId": bool(request)})
    with service.bus.connect() as db:
        _tables(db)
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT * FROM output_requests WHERE id=?", (request,)).fetchone() if request else None
        if prior and prior["intent"] != intent:
            return failure("conflict", "requestId already describes different output bytes or metadata")
        existing = db.execute("SELECT row_json FROM published_outputs WHERE fingerprint=?", (fingerprint,)).fetchone()
        if existing:
            row = json.loads(existing[0])
            event = None
        else:
            previous = db.execute("SELECT id FROM published_outputs WHERE path=? AND kind=? AND session_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1", (str(path), kind, session, run)).fetchone()
            row = {"id": uuid.uuid4().hex, "kind": kind, "title": title, "path": str(path), "name": path.name,
                   "mediaType": media, "size": size, "sha256": digest, "createdAt": now(),
                   "sessionId": session, "runId": run, "metadata": metadata, "previousId": previous[0] if previous else None}
            if previous and verdict and verdict["previousId"] == previous[0]:
                row["changeVerdict"] = verdict
            elif previous:
                # Another version landed between the judgement and this write: never attach a verdict about other bytes.
                row["changeVerdict"] = {**(verdict or _held_base(previous[0])), "previousId": previous[0], "decision": "hold", "option": None,
                                        "route": "stale", "heldFor": "owner",
                                        "reason": "Another version was published while this one was judged; held for the owner"}
            db.execute("INSERT INTO published_outputs VALUES(?,?,?,?,?,?,?)", (row["id"], fingerprint, str(path), kind, session, run, json.dumps(row)))
            payload = {"artifact": row}
            cursor = db.execute("INSERT INTO events(ts,action,payload) VALUES(?,?,?)", (row["createdAt"], "artifact.published", json.dumps(payload)))
            event = {"id": str(cursor.lastrowid), "ts": row["createdAt"], "action": "artifact.published", "payload": payload}
        if request and not prior:
            db.execute("INSERT INTO output_requests VALUES(?,?,?)", (request, intent, row["id"]))
    if event:
        with service.bus.changed:
            service.bus.changed.notify_all()
    return {"ok": True, "artifact": row, "replayed": existing is not None, **({"event": event} if event else {})}


def listing(service, args):
    limit, offset = args.get("limit", 50), args.get("offset", 0)
    if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
        raise ValueError("Use limit 1–200 and a nonnegative offset")
    conditions, values = [], []
    for key, column in (("kind", "kind"), ("sessionId", "session_id"), ("runId", "run_id")):
        if key in args and args[key] != "":
            value = _text(args, key)
            if key == "kind" and value not in KINDS:
                raise ValueError("Unknown output kind")
            if key == "sessionId" and value.startswith("external:") and value.count(":") >= 3:
                # The chat list names a chat external:<app>:<device>:<id>; its agent publishes under <id> (a Neyvia
                # conversation id, a Claude Code session id), so the card reads both.
                conditions.append("(session_id=? OR session_id=?)")
                values += [value, value.split(":", 3)[3]]
                continue
            conditions.append(column + "=?")
            values.append(value)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with service.bus.connect() as db:
        _tables(db)
        db.execute("BEGIN")
        total = db.execute("SELECT COUNT(*) FROM published_outputs" + where, values).fetchone()[0]
        rows = db.execute("SELECT row_json FROM published_outputs" + where + " ORDER BY rowid DESC LIMIT ? OFFSET ?", [*values, limit, offset]).fetchall()
    return {"ok": True, "artifacts": [json.loads(row[0]) for row in rows], "total": total, "limit": limit, "offset": offset}


def get(service, args):
    identity = _text(args, "id", 100) if args.get("id") else None
    target = str(_path(service, _text(args, "path"))) if not identity else None
    with service.bus.connect() as db:
        _tables(db)
        saved = (db.execute("SELECT row_json FROM published_outputs WHERE id=?", (identity,)).fetchone()
                 if identity else db.execute("SELECT row_json FROM published_outputs WHERE path=? ORDER BY rowid DESC LIMIT 1", (target,)).fetchone())
    if not saved:
        return failure("missing", "That output publication does not exist")
    row = json.loads(saved[0])
    path = _path(service, row["path"])
    if not path.is_file():
        return {"ok": True, "artifact": row, "availability": "missing"}
    digest, _ = _digest(path)
    return {"ok": True, "artifact": row, "availability": "available" if digest == row["sha256"] else "changed", "currentSha256": digest}


def call(service, name, args):
    if not isinstance(args, dict):
        raise ValueError("Output arguments must be an object")
    if name == "app.open":
        from .neyvia_voice import call as navigate
        return navigate(service, name, args)
    if name == "artifact.publish":
        return publish(service, args)
    if name == "artifact.list":
        return listing(service, args)
    if name in {"artifact.get", "artifact.open"}:
        result = get(service, args)
        if name == "artifact.get" or not result["ok"]:
            return result
        if result["availability"] != "available":
            return failure("conflict" if result["availability"] == "changed" else "missing", "The published output has changed" if result["availability"] == "changed" else "The output file is missing")
        from .neyvia_panes import open_artifact
        row = result["artifact"]
        preview = open_artifact(service.bus.root, {"path": row["path"]})
        if not preview.get("ok"):
            return preview
        # A saved .patch is a publication, whereas the existing diff pane reads
        # live git changes from an active chat. Show the published patch bytes.
        kind = "file" if preview["kind"] == "other" else "artifact"
        payload = {"kind": kind, "target": row["path"]}
        from .cl.renderer_effects import show
        return {**show(service, payload), "artifact": row, "preview": preview}
    raise ValueError("Unknown output operation")


def handle_command(backend, command, payload):
    from .neyvia_workspace_tools import workspace_for
    expected = payload.get("_expectedStateRoot")
    if expected and Path(expected).resolve() != backend.root.resolve():
        return failure("conflict", "The output service belongs to a different workspace")
    try:
        return call(workspace_for(backend.root, backend), COMMANDS[command], payload)
    except (ValueError, TypeError, OSError) as exc:
        return failure(getattr(exc, "status", "invalid"), str(exc))
