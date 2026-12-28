"""Durable operator questions for agent runs."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from .harness_jobs import _exclusive_job_lock
from .shown_text import shown

_RELATIVE_PATH = ".agent_control/agent_questions.json"
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()

# An ask_user answer is conversational, not an approval mechanism. Keep
# authority-related questions for the owner even if an option is recommended.
# Inspect every option and context, not just the chosen option: rejecting a
# request can itself be the choice the user needs to make.
_AUTHORITY_QUESTION = re.compile(
    r"\b(?:approv\w*|authori[sz]\w*|permiss\w*|consent|grant\w*|revo(?:ke|cation|ked)|"
    r"allowlist|blocklist|whitelist|security|sandbox|privileg\w*|elevat\w*|"
    r"full[ -]?access|danger[ -]?mode|read[ -]?only|workspace[ -]?(?:access|mode)|"
    r"access[ -]?(?:level|mode|scope)|tool[ -]?(?:scope|access|grant)|"
    r"switch\s+(?:me\s+)?to\s+(?:full|workspace|read[ -]?only))\b", re.I)


_SAVED: dict[str, tuple[tuple[int, int, int], list[dict[str, Any]]]] = {}


def question_root(default: Path) -> Path:
    """The host-selected question store, or the CLI's local control root."""
    return Path(os.environ.get('NEYVIA_QUESTION_ROOT') or default)


def conversation_question_roots(host: Path, row: dict[str, Any], workspaces: dict[str, dict[str, Any]]) -> list[Path]:
    """Host plus this chat's recorded workspace, for questions saved by older runtimes."""
    host = Path(host).resolve()
    metadata = row.get('metadata') if isinstance(row.get('metadata'), dict) else {}
    workspace = workspaces.get(str(row.get('workspaceId') or ''), {})
    location = metadata.get('workspacePath') or metadata.get('executionRoot') or workspace.get('root_path')
    roots = [host]
    if isinstance(location, str) and location.strip():
        project = Path(location).expanduser().resolve()
        if project != host and store_path(project).is_file():
            roots.append(project)
    return roots


def belongs_to_conversation(row: dict[str, Any], conversation_id: str) -> bool:
    """An explicit conversation binding takes precedence over a session alias."""
    return (row.get('conversationId') == conversation_id if row.get('conversationId')
            else row.get('sessionId') == conversation_id)


def store_path(root: Path) -> Path:
    return Path(root) / _RELATIVE_PATH


def _lock(path: Path) -> threading.RLock:
    # The cross-process guard lives next to the store, including on the first
    # read in a fresh workspace where no question has ever been written.
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any, label: str, maximum: int, *, required: bool = True) -> str:
    if not isinstance(value, str):
        if required or value is not None:
            raise ValueError(f"{label} must be text")
        return ""
    value = value.strip()
    if required and not value:
        raise ValueError(f"{label} is required")
    if len(value) > maximum:
        raise ValueError(f"{label} exceeds {maximum} characters")
    return value


def _read(path: Path, *, strict: bool = False) -> list[dict[str, Any]]:
    for attempt in range(20):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            break
        except FileNotFoundError:
            return []
        except PermissionError as exc:
            # A writer's atomic replace can hold the name for a moment on Windows.
            if attempt == 19:
                raise ValueError(f"invalid question store: {exc}") from exc
            time.sleep(0.025)
        except OSError as exc:
            raise ValueError(f"invalid question store: {exc}") from exc
        except ValueError as exc:
            if strict:  # what waited for an answer is not known, so nothing goes on by itself
                raise ValueError(f"invalid question store: {exc}") from exc
            value = None
            break
    if not strict and not isinstance(value, list):
        from .state_recovery import read_saved
        return [item for item in read_saved(path, path.parents[1], "The list of questions your agents asked could not be read, so it starts empty. Ask an "
                                            "agent that still waits to ask again.", shape=list) or [] if isinstance(item, dict)]
    if not isinstance(value, list):
        raise ValueError("invalid question store: expected an array")
    if strict and any(not isinstance(item, dict) or item.get("status") not in ("pending", "answered", "expired") for item in value):
        raise ValueError("invalid question store: unrecognised question record")
    if strict and any(item.get("status") == "pending" and any(
            not isinstance(item.get(key), str) or not item[key].strip()
            for key in ("questionId", "sessionId")) for item in value):
        raise ValueError("invalid question store: pending question identity is unavailable")
    return [item for item in value if isinstance(item, dict)]


@contextmanager
def admission_fence(roots: list[Path]):
    """Lock all question stores in path order, then yield pending rows without relocking.

    Recovery lock order is question stores -> broker/run store. Never call a
    question API inside this context: the OS guard is not reentrant. Include
    absent legacy stores so a first publication also serializes with admission.
    """
    paths = {os.path.normcase(str(store_path(Path(root)).resolve())): store_path(Path(root)).resolve() for root in roots}
    with ExitStack() as stack:
        for key in sorted(paths):
            path = paths[key]
            stack.enter_context(_lock(path))
            stack.enter_context(_exclusive_job_lock(path))
        yield [dict(row) for key in sorted(paths) for row in _read(paths[key], strict=True)
               if row.get("status") == "pending"]


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="agent-questions-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        # Readers open the store without the cross-process guard (list_questions). On Windows a reader's open
        # handle can refuse the replace for a moment; retry briefly instead of failing the question write.
        for attempt in range(40):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.025)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def request_question(
    root: Path,
    session_id: str,
    question: str,
    options: list[str] | None = None,
    context: str = "",
    *, conversation_id: str = "", title: str = "", across_turns: bool = False,
    leaves: list[dict[str, str]] | None = None, resume_chat: bool = False, asked_by: str = "",
) -> dict[str, Any]:
    """``title`` replaces the card's heading (the browser's send / pay stop reads "<app> needs your approval").
    ``across_turns``: the agent ends its turn and continues on the answer, so its own later messages and its ended run
    do not retire the question (connected_sessions.attention). ``asked_by`` is "agent" when the agent asked in its own
    words; without it the card of a question across turns is Neyvia's own stop (connected_sessions.neyvia)."""
    session = _text(session_id, "session_id", 200)
    # Written out once, here: the card, the bell, the phone and the answer that comes back all hold the same words.
    prompt = shown(_text(question, "question", 1000))
    detail = shown(_text(context, "context", 2000, required=False))
    conversation = _text(conversation_id, "conversation_id", 200, required=False)
    normalized_options: list[str] = []
    if options is not None:
        if not isinstance(options, list) or len(options) > 3:
            raise ValueError("options must contain at most 3 items")
        for option in options:
            item = shown(_text(option, "option", 200))
            if item in normalized_options:
                raise ValueError("options must be unique")
            normalized_options.append(item)
    path = Path(root) / _RELATIVE_PATH
    with _lock(path), _exclusive_job_lock(path):
        rows = _read(path)
        pending = next((row for row in rows if row.get("sessionId") == session and row.get("status") == "pending"), None)
        if pending:
            if pending.get("question") == prompt and pending.get("options", []) == normalized_options and pending.get("context", "") == detail and pending.get("conversationId", "") == conversation:
                from .neyvia_notify import question_attention
                question_attention(root, pending)
                return dict(pending)
            raise ValueError("session already has a pending question")
        row = {
            "questionId": f"q-{uuid.uuid4().hex}",
            "sessionId": session,
            "conversationId": conversation,
            "question": prompt,
            "options": normalized_options,
            "context": detail,
            "status": "pending",
            "createdAt": _now(),
            **({"title": shown(str(title)[:200])} if title else {}),
            **({"acrossTurns": True} if across_turns or resume_chat else {}),
            **({"resumeChat": True} if resume_chat else {}),
            **({"askedBy": asked_by} if asked_by else {}),
            **({"leaves": [{"label": shown(str(item.get("label") or "")[:40]), "value": shown(str(item.get("value") or "")[:1400])}
                           for item in leaves[:4] if isinstance(item, dict)]} if leaves else {}),
        }
        before = [dict(item) for item in rows]
        rows.append(row)
        _write(path, rows)
        from .proofs_a_control import check_questions
        check_questions(path, before, rows, row, "request")
        from .neyvia_notify import question_attention
        question_attention(root, row)
        return dict(row)


def resume_context(row: dict[str, Any]) -> dict[str, Any] | None:
    """The SDK may pass its question context as JSON inside a text field."""
    if not row.get("resumeChat") or not row.get("context"):
        return None
    from .question_context import normalize
    try:
        return normalize(row["context"])
    except RecursionError:
        return None


def settle_or_request(root: Path, session_id: str, question: str, options: list[str] | None = None,
                      context: str = "", *, conversation_id: str = "", purpose: str = "",
                      resume_chat: bool = False, across_turns: bool = False) -> dict[str, Any]:
    from .ui_visibility import invoke
    return invoke(root, "neyvia.ask_user", {},
                  lambda: _settle_or_request(root, session_id, question, options, context,
                                            conversation_id=conversation_id, purpose=purpose,
                                            resume_chat=resume_chat, across_turns=across_turns), session_id=session_id)


def _settle_or_request(
    root: Path,
    session_id: str,
    question: str,
    options: list[str] | None = None,
    context: str = "",
    *, conversation_id: str = "", purpose: str = "", resume_chat: bool = False, across_turns: bool = False,
) -> dict[str, Any]:
    """The ask_user tools' entry: in Danger mode a question with one option the agent marked "(Recommended)" (and
    nothing on owner_trust.STILL_ASKS) is answered with it at once and saved as answered by Neyvia, so the chat shows
    it and no card, bell or phone asks Paul; any other question waits for him (request_question)."""
    from .owner_trust import self_answer
    try:
        # A caller that knows this is an authority decision can mark it as
        # such. Unmarked legacy callers also get the text guard, but language
        # classification is not an authorization boundary.
        authority = bool(purpose and purpose != "reversible-choice") or bool(_AUTHORITY_QUESTION.search(
            "\n".join(str(part or "") for part in [question, context, *(options if isinstance(options, list) else [])])))
        chosen = None if authority else self_answer(root, question if isinstance(question, str) else "", options if isinstance(options, list) else None,
                                                   context if isinstance(context, str) else "")
    except Exception:  # noqa: BLE001 - when Neyvia cannot judge, Paul is asked as before
        chosen = None
    if chosen is None or len(options) > 3:
        return request_question(root, session_id, question, options, context,
                                conversation_id=conversation_id, resume_chat=resume_chat, across_turns=across_turns,
                                asked_by="agent")
    session = _text(session_id, "session_id", 200)
    prompt = _text(question, "question", 1000)
    detail = _text(context, "context", 2000, required=False)
    conversation = _text(conversation_id, "conversation_id", 200, required=False)
    now = _now()
    row = {"questionId": f"q-{uuid.uuid4().hex}", "sessionId": session, "conversationId": conversation, "question": prompt,
           "options": [str(option)[:200] for option in options[:3]], "context": detail, "status": "answered", "createdAt": now,
           "answer": chosen, "answeredAt": now, "answeredBy": "neyvia",
           "settledBecause": "Danger mode is on and the agent marked this option as the recommended reversible choice"}
    path = Path(root) / _RELATIVE_PATH
    with _lock(path), _exclusive_job_lock(path):
        _write(path, [*_read(path), row])
    return {**row, "note": ("Neyvia answered this for the person without asking them: " + chosen + ". Carry on with it, and say in "
                            "your reply what you chose so they can change it.")}


def supersede_question(root: Path, question_id: str, reason: str) -> None:
    """Retire an exact obsolete request without inventing an answer or authority."""
    path = store_path(root)
    with _lock(path), _exclusive_job_lock(path):
        rows = _read(path, strict=True)
        for row in rows:
            if row.get("questionId") == question_id and row.get("status") == "pending":
                row.update(status="expired", supersededAt=_now(), supersededBecause=reason)
                _write(path, rows)
                from .neyvia_notify import notifier
                notifier(root).resolve(request_id=question_id, reason=reason)
                return


def adopt_stranded(folder: Path, root: Path, session_ids) -> list[dict[str, Any]]:
    """Move unanswered questions that a chat's tools saved in the chat's own folder (before 30 Oct they could) into the
    service store ``root``, where the chat card, sidebar, bell and phone read them. Only questions of ``session_ids``
    move; nothing is answered. The folder copy is kept, closed as moved (status ``expired`` with ``movedTo``, a status
    every strict reader knows), so the folder's own tools stop treating it as pending."""
    wanted = {str(value) for value in session_ids if value}
    source, target = store_path(folder), store_path(root)
    if not wanted or not source.is_file() or source.resolve() == target.resolve():
        return []
    with _lock(source), _exclusive_job_lock(source):
        try:
            rows = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"invalid question store: {exc}") from exc
        if not isinstance(rows, list):
            raise ValueError("invalid question store: expected an array")
        # Entries that are not questions stay in the folder file untouched; a row without an id can't be answered
        # in the service store and would break every later question saved there, so it stays too.
        stranded = [row for row in rows if isinstance(row, dict) and row.get("status") == "pending"
                    and row.get("sessionId") in wanted and isinstance(row.get("questionId"), str) and row["questionId"].strip()]
        if not stranded:
            return []
        with _lock(target), _exclusive_job_lock(target):
            kept = _read(target)
            known = {row.get("questionId") for row in kept}
            # A session keeps one pending question: one that already waits in the service store goes first, and the
            # stranded one moves on a later look, after it is answered.
            busy = {row.get("sessionId") for row in kept if row.get("status") == "pending"}
            moving, moved = [], []
            for row in stranded:
                if row.get("questionId") in known:
                    moving.append(row)  # an earlier move landed; only the folder mark is missing
                elif row.get("sessionId") not in busy:
                    busy.add(row.get("sessionId"))
                    moving.append(row)
                    moved.append({**row, "movedFrom": str(source)})
            if moved:
                _write(target, [*kept, *moved])
        if not moving:
            return []
        at = _now()
        for row in moving:
            row.update(status="expired", movedTo=str(target), movedAt=at, supersededAt=at,
                       supersededBecause="Moved to Neyvia's question inbox, where it can be seen and answered.")
        _write(source, rows)
        return [dict(row) for row in moved]


def list_questions(root: Path, session_id: str | None = None, pending_only: bool = True) -> list[dict[str, Any]]:
    path = Path(root) / _RELATIVE_PATH
    session = _text(session_id, "session_id", 200, required=False) if session_id is not None else None
    # A read never takes the cross-process mutation guard. Writes replace the file atomically, so a reader sees the
    # whole old or whole new store. 13 Nov: chat lists and page reads called this many times a second under the guard,
    # starving a native turn's prompt build for 10 s, so the turn failed ("This could not finish").
    rows = _saved_rows(path)
    result = [dict(row) for row in rows if (session is None or row.get("sessionId") == session) and (not pending_only or row.get("status") == "pending")]
    from .proofs_a_control import check_question_list
    check_question_list(rows, session, pending_only, result)
    return result


def _saved_rows(path: Path) -> list[dict[str, Any]]:
    """The store's rows for a reader, parsed again only when the file was replaced. One chat read asks three or four
    times, and each took the lock, made the folder and parsed an unchanged file (17 Dec). Callers copy what they hand out."""
    def stamp():
        try:
            found = path.stat()
        except FileNotFoundError:
            return None
        except OSError:
            return object()  # being replaced this moment: read it under the lock, keep nothing
        return found.st_mtime_ns, found.st_size, found.st_ino  # every write is a new file
    name, now = str(path), stamp()
    if now is None:
        return []
    kept = _SAVED.get(name)
    if kept is not None and kept[0] == now:
        return kept[1]
    with _lock(path):
        rows = _read(path)
    if stamp() == now:
        if len(_SAVED) >= 64:
            _SAVED.clear()
        _SAVED[name] = (now, rows)
    return rows


def answer_question(root: Path, question_id: str, answer: str, *, conversation_id=None, allowed_sessions=None, during_run_id="") -> dict[str, Any]:
    identifier = _text(question_id, "question_id", 200)
    response = _text(answer, "answer", 12000)
    during_run = _text(during_run_id, "during_run_id", 200, required=False)
    path = Path(root) / _RELATIVE_PATH
    with _lock(path), _exclusive_job_lock(path):
        rows = _read(path)
        for row in rows:
            if row.get("questionId") != identifier:
                continue
            if conversation_id is not None and not (row.get("conversationId") == conversation_id or (not row.get("conversationId") and row.get("sessionId") in (allowed_sessions or []))):
                raise ValueError("Question does not belong to this conversation")
            if row.get("status") == "answered":
                if row.get("answer") == response:
                    from .neyvia_notify import notifier
                    notifier(root).resolve(request_id=identifier)
                    return dict(row)
                raise ValueError("question is already answered")
            if row.get("status") == "expired":
                raise ValueError("This question is no longer open. Read the latest chat before replying.")
            before = [dict(item) for item in rows]
            row["status"] = "answered"
            row["answer"] = response
            row["answeredAt"] = _now()
            if during_run:
                row["answeredDuringRunId"] = during_run
            _write(path, rows)
            from .proofs_a_control import check_questions
            check_questions(path, before, rows, row, "answer")
            from .neyvia_notify import notifier
            notifier(root).resolve(request_id=identifier)
            return dict(row)
    raise ValueError("question not found")


def expire_question(root: Path, question_id: str, reason: str) -> dict[str, Any] | None:
    """End a question nobody can answer any more (weeks old, or its agent is gone). It stays as history, no longer pending."""
    identifier = _text(question_id, "question_id", 200)
    path = Path(root) / _RELATIVE_PATH
    with _lock(path), _exclusive_job_lock(path):
        rows = _read(path)
        for row in rows:
            if row.get("questionId") == identifier and row.get("status") == "pending":
                row.update(status="expired", expiredAt=_now(), expiredReason=_text(reason, "reason", 300))
                _write(path, rows)
                return dict(row)
    return None


def answer_pending_question(root: Path, session_id: str, answer: str) -> dict[str, Any] | None:
    session = _text(session_id, "session_id", 200)
    pending = list_questions(root, session, pending_only=True)
    if not pending:
        return None
    latest = pending[-1]
    return answer_question(root, latest["questionId"], answer)


def question_context(root, session_id, *, conversation_id="", max_characters=4000):
    """Keep exact scoped answers or an explicit retrieval requirement; never summarize consent."""
    if type(max_characters) is not int or not 600 <= max_characters <= 16000:
        raise ValueError("Question context budget must be between 600 and 16000 characters")
    rows = [row for row in list_questions(root, pending_only=False)
            if (conversation_id and row.get("conversationId") == conversation_id)
            or (row.get("sessionId") == session_id and not row.get("conversationId"))]
    result = {"scope": conversation_id or session_id, "entries": [], "omittedCount": 0,
              "requiresRetrieval": False, "authorityGranted": False,
              "retrievalPath": str(Path(root) / _RELATIVE_PATH)}
    for row in reversed(rows):
        result["entries"].append(row)
        if len(json.dumps(result, ensure_ascii=False, separators=(",", ":"))) > max_characters - 80:
            result["entries"].pop()
    result["entries"].reverse()
    result["omittedCount"] = len(rows)-len(result["entries"])
    result["requiresRetrieval"] = result["omittedCount"] > 0
    return result
