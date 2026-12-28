"""Lessons from Neyvia's own mistakes, used the next time the same situation comes.

Four situations, each seen by Neyvia itself, with no model call:

* repeat-brief: the same brief goes out again to a receiver that never answered;
* approval-wait: a run sits for an hour or more on one approval;
* remade-file: a finished file is asked for, and made, a second time;
* unseen-done: work is called finished on tests alone and the person then finds it wrong on sight.

One short lesson per situation and place: the cause, and what to do instead. It acts where the situation happens (the
send is held, the sound is handed back, the turn is sent back once to look, the chat is warned before the person
leaves). Each use is counted as helped or not. Twice without helping, or 90 days unused, and it is dropped.
Words are only added to a turn when a lesson matches it. "Forget that lesson" drops the last one used.
Off: NEYVIA_SITUATION_LESSONS=0.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger("neyvia.lessons")

LESSONS = {
    "repeat-brief": ("It was sent again without checking the receiver was answering.",
                     "Check it answers (a one-line message or its status) before sending a brief again."),
    "approval-wait": ("The run needed a click and nobody was there to give it.",
                      "Ask for every click up front, do the parts that need none first, never stop the whole run on one."),
    "remade-file": ("Nobody looked for the finished file before making it again.",
                    "List what already exists and reuse it before making anything."),
    "unseen-done": ("Tests passed, but nobody looked at the result.",
                    "Look at the result itself (screenshot, render, play it) before saying it is finished."),
}
EXPIRY = 90 * 86400
LONG_WAIT = 3600          # one approval left this long counts as a lost wait
BRIEF_CHARS = 200         # shorter than this is a reply ("go on"), not a brief
BRIEF_MEMORY = 12 * 3600
SILENT_AFTER = 300        # a send still without a word after this long counts as unanswered
KEEP = 300
NO_CLICKS = frozenset({"full-access", "full", "bypassPermissions", "danger-full-access", "auto", "dontAsk", "never"})

_UNATTENDED = re.compile(r"\b(?:overnight|tonight|all night|while i(?:'m| am)? (?:away|out|asleep|sleep(?:ing)?)|"
                         r"go(?:ing)? to (?:bed|sleep)|on your own|by yourself|keep going|until (?:the )?morning|until i(?:'m| am) back|"
                         r"unattended|cette nuit|toute la nuit|pendant que je dors)\b", re.I)
_MAKING = re.compile(r"\b(?:make|generate|create|render|record|produce|redo|g[ée]n[èe]re|fais|cr[ée]e)\b.{0,60}?"
                     r"\b(?:sounds?|sfx|audio|music|sprites?|textures?|models?|images?|videos?|assets?|sons?|bruitages?)\b", re.I)
_SEEN_WORK = re.compile(r"\b(?:ui|screen|page|menu|layout|design|game|level|sprite|button|panel|animation|image|video|chart|hud|css|"
                        r"interface|[ée]cran|jeu)\b", re.I)
_WORK = re.compile(r"\b(?:fix|make|build|change|add|improve|redo|update|clean|polish|corrige|fais|am[ée]liore)\w*\b", re.I)
# The person looked and it is wrong. "Fix the broken test" is a request, not this.
_LOOKS_WRONG = re.compile(
    r"\b(?:(?:it|this|that)(?:'s| is)?|looks?|still|you(?:r)? \w+ is)\s+(?:(?:so|very|really|completely|totally|just|still|all)\s+)?"
    r"(?:wrong|broken|bad|ugly|off|weird|terrible|horrible|not (?:right|working|what i)|like (?:shit|crap)|a mess)\b|"
    r"\b(?:that'?s not it|not what i (?:asked|wanted|meant)|can'?t see (?:anything|it)|nothing (?:shows|appears|displays)|"
    r"(?:is|are) (?:overlapping|cut off|misaligned|invisible)|c'est (?:moche|cass[ée]|faux)|(?:ça|ca) (?:marche|va) pas)\b", re.I)
_FORGET = re.compile(r"\b(?:forget|drop|delete|remove|oublie)\b.{0,20}\b(?:that|this|the last|cette|la) (?:lesson|le[çc]on)\b", re.I)
_VISUAL_FILE = re.compile(r"\.(?:jsx|tsx|vue|svelte|css|scss|html|svg|png|jpe?g|webp|gif|tscn|gd|shader|gdshader|swift)$", re.I)


def enabled() -> bool:
    return os.environ.get("NEYVIA_SITUATION_LESSONS", "1").strip().lower() not in {"0", "off", "false"}


# --------------------------------------------------------------------------- storage

def path_for(root) -> Path:
    from .ui_command_bus import state_root
    return state_root(Path(root)) / ".neyvia" / "lessons" / "situations.json"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"lessons": data.get("lessons") or {}, "watch": data.get("watch") or {}}


def _change(root, work):
    """Read, let ``work`` alter it, write it back, all under one lock. A lesson is help: it never fails a turn."""
    if not enabled() or not root:
        return None
    try:
        from .state_recovery import file_transaction
        path = path_for(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with file_transaction(path.with_name("situations.lock")):
            data = _read(path)
            before = json.dumps(data, sort_keys=True)
            result = work(data)
            if json.dumps(data, sort_keys=True) != before:
                part = path.with_name(f"situations.{os.getpid()}.tmp")
                part.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
                os.replace(part, path)
        return result
    except Exception:  # noqa: BLE001
        log.warning("situation lesson unavailable", exc_info=True)
        return None


def lessons(root) -> dict:
    return _read(path_for(root))["lessons"] if root else {}


def _key(kind: str, place: str) -> str:
    return kind + ":" + str(place or "")


def _project(folder) -> str:
    return str(Path(folder).resolve()) if folder else ""


def _current(data: dict, kind: str, place: str, now: float) -> dict | None:
    row = data["lessons"].get(_key(kind, place))
    if not row or row.get("retired") or now - row.get("lastUsed", 0) > EXPIRY:
        return None
    return row


def _learn(data: dict, kind: str, place: str, evidence: str, now: float) -> dict | None:
    """One lesson per situation and place. One dropped for not helping stays dropped for 90 days."""
    key = _key(kind, place)
    row = data["lessons"].get(key)
    if row and row.get("retired") and now - row.get("retiredAt", 0) < EXPIRY:
        return None
    if not row or row.get("retired"):
        cause, action = LESSONS[kind]
        row = data["lessons"][key] = {"kind": kind, "place": str(place or ""), "cause": cause, "action": action,
                                      "used": 0, "helped": 0, "failed": 0, "learned": time.strftime("%Y-%m-%d", time.localtime(now))}
    row["evidence"] = evidence[:240]
    row["lastUsed"] = now
    return row


def _use(data: dict, row: dict, now: float) -> dict:
    row["used"] += 1
    row["lastUsed"] = now
    data["watch"]["lastUsedLesson"] = _key(row["kind"], row["place"])
    return row


def _outcome(data: dict, key: str, helped: bool, now: float) -> None:
    row = data["lessons"].get(key)
    if not row or row.get("retired"):
        return
    row["helped" if helped else "failed"] += 1
    if row["failed"] >= 2 and row["failed"] > row["helped"]:
        row["retired"], row["retiredAt"] = "it did not help", now


def learn(root, kind: str, place: str, evidence: str, *, now: float | None = None) -> dict | None:
    now = time.time() if now is None else now
    return _change(root, lambda data: _learn(data, kind, place, evidence, now))


def outcome(root, kind: str, place: str, helped: bool, *, now: float | None = None) -> None:
    now = time.time() if now is None else now
    _change(root, lambda data: _outcome(data, _key(kind, place), helped, now))


def line(row: dict) -> str:
    return f"Lesson from {row['learned']}: {row['action']} ({row['cause']})"


# --------------------------------------------------------------------------- the same brief into silence

def _digest(message: str) -> str:
    return hashlib.sha256(" ".join(str(message).split()).casefold().encode()).hexdigest()[:24]


def before_brief(root, app: str, message: str, run_id: str, *, author: str = "person", silent=None,
                 now: float | None = None) -> str:
    """Why this brief should not go out now, or "". A send that is allowed is written down.

    The person's own sends are never held. ``silent(run_id)`` says whether a run still going has said nothing."""
    if len(str(message)) < BRIEF_CHARS:
        return ""
    now = time.time() if now is None else now

    def work(data):
        watch = data["watch"]
        briefs = watch.setdefault("briefs", {})
        rows = [row for row in briefs.get(app + ":" + _digest(message), []) if now - row["at"] < BRIEF_MEMORY]
        briefs[app + ":" + _digest(message)] = rows
        alive = watch.get("alive", {}).get(app, 0)
        unanswered = [row for row in rows if row["at"] > alive and (row.get("answered") is False or (
            row.get("answered") is None and now - row["at"] > SILENT_AFTER and (silent is None or silent(row["run"]))))]
        row = _current(data, "repeat-brief", app, now)
        if author != "person" and unanswered and len(unanswered) >= (1 if row else 2):
            row = row or _learn(data, "repeat-brief", app,
                                f"One brief was sent {len(unanswered)} times to {app} and nothing answered.", now)
            if row:
                _use(data, row, now)
                watch.setdefault("held", {})[app] = _digest(message)
                return (f"Held, not sent: this same brief already went to {app} {len(unanswered)} time(s) with no answer. "
                        f"{line(row)} It goes through once anything on {app} answers.")
        rows.append({"run": run_id, "at": now, "answered": None,
                     "afterHold": author != "person" and watch.get("held", {}).get(app) == _digest(message)})
        if len(briefs) > KEEP:
            for old in sorted(briefs, key=lambda key: max((item["at"] for item in briefs[key]), default=0))[:-KEEP]:
                del briefs[old]
        return ""

    return _change(root, work) or ""


def brief_ended(root, app: str, run_id: str, answered: bool, *, now: float | None = None) -> None:
    now = time.time() if now is None else now

    def work(data):
        watch = data["watch"]
        if answered:
            watch.setdefault("alive", {})[app] = now
        for rows in watch.get("briefs", {}).values():
            for row in rows:
                if row["run"] == run_id and row.get("answered") is None:
                    row["answered"] = bool(answered)
                    if row.get("afterHold"):
                        watch.get("held", {}).pop(app, None)
                        _outcome(data, _key("repeat-brief", app), bool(answered), now)

    if enabled() and root and path_for(root).is_file():
        _change(root, work)


# --------------------------------------------------------------------------- a night on one click

def approval_waited(root, run_id: str, seconds: float, *, now: float | None = None) -> None:
    if seconds < LONG_WAIT:
        return
    now = time.time() if now is None else now

    def work(data):
        warned = data["watch"].get("warned", {})
        if warned.pop(run_id, None):
            _outcome(data, _key("approval-wait", ""), False, now)
        _learn(data, "approval-wait", "", f"One approval waited {seconds / 3600:.1f} hours.", now)

    _change(root, work)


def approval_warning(root, message: str, mode: str, run_id: str, *, persistent: bool = False,
                     now: float | None = None) -> dict | None:
    """The lesson, when this run could stop on a click and the person may be about to leave."""
    now = time.time() if now is None else now
    if not mode or mode in NO_CLICKS:
        return None
    hour = time.localtime(now).tm_hour
    if not (persistent or _UNATTENDED.search(str(message)) or hour >= 22 or hour < 6):
        return None

    def work(data):
        row = _current(data, "approval-wait", "", now)
        if row:
            _use(data, row, now)
            data["watch"].setdefault("warned", {})[run_id] = now
        return dict(row) if row else None

    return _change(root, work) if lessons(root) else None


def run_ended(root, run_id: str, *, now: float | None = None) -> None:
    """A warned run that ended without a long wait is one the lesson helped."""
    now = time.time() if now is None else now

    def work(data):
        if data["watch"].get("warned", {}).pop(run_id, None):
            _outcome(data, _key("approval-wait", ""), True, now)

    if enabled() and root and path_for(root).is_file():
        _change(root, work)


# --------------------------------------------------------------------------- made a second time

def made_again(root, folder, signature: str, *, again: bool = False, now: float | None = None) -> dict | None:
    """What to hand back instead of making this again: {"path", "lesson"}, or None to make it."""
    now = time.time() if now is None else now
    place = _project(folder)

    def work(data):
        # A file handed back was either wanted (helped) or asked for again as a new one (not).
        handed = data["watch"].setdefault("handedBack", {}).pop(place, None)
        if handed:
            _outcome(data, _key("remade-file", place), not (again and handed == signature), now)
        earlier = data["watch"].get("made", {}).get(signature)
        if again or not earlier or not Path(earlier["path"]).is_file():
            return None
        row = _current(data, "remade-file", place, now)
        if row:
            _use(data, row, now)
            data["watch"]["handedBack"][place] = signature
            return {"path": earlier["path"], "lesson": line(row)}
        _learn(data, "remade-file", place, f"{Path(earlier['path']).name} was asked for and made a second time.", now)
        return None

    return _change(root, work)


def made(root, signature: str, path, *, now: float | None = None) -> None:
    now = time.time() if now is None else now

    def work(data):
        rows = data["watch"].setdefault("made", {})
        rows.pop(signature, None)
        rows[signature] = {"path": str(path), "at": now}
        for old in list(rows)[:-KEEP]:
            del rows[old]

    _change(root, work)


def signature(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


# --------------------------------------------------------------------------- finished on tests, wrong on sight

def before_done(root, folder, files, *, looked: bool, claimed: bool, can_send_back: bool = True,
                now: float | None = None) -> str:
    """The send-back text when a lesson says to look first, or "". Also notes what was called done unseen."""
    now = time.time() if now is None else now
    place = _project(folder)
    visual = sorted(str(name) for name in files if _VISUAL_FILE.search(str(name)))

    def work(data):
        watch = data["watch"]
        unseen = watch.setdefault("unseen", {})
        if not visual or not claimed:
            return ""
        row = _current(data, "unseen-done", place, now)
        entry = unseen.get(place) or {}
        unseen[place] = {"at": now, "files": [Path(name).name for name in visual[:3]], "looked": looked,
                         "sentBack": bool(entry.get("sentBack"))}
        if row and not looked and can_send_back:
            _use(data, row, now)
            unseen[place]["sentBack"] = True
            return (f"Not finished yet: nobody has looked at {', '.join(unseen[place]['files'])}. {line(row)} "
                    "Open it, check what the person would see at first sight, fix that, then answer.")
        return ""

    return _change(root, work) or ""


def person_said(root, folder, message: str, *, now: float | None = None) -> None:
    """The person's next message is the verdict on the last thing called done, and can drop a lesson."""
    now = time.time() if now is None else now
    place = _project(folder)
    text = str(message)[:600]

    def work(data):
        watch = data["watch"]
        if _FORGET.search(text):
            row = data["lessons"].get(watch.get("lastUsedLesson", ""))
            if row:
                row["retired"], row["retiredAt"] = "the person dropped it", now
            return
        entry = watch.get("unseen", {}).pop(place, None)
        if not entry or now - entry["at"] > BRIEF_MEMORY:
            return
        wrong = bool(_LOOKS_WRONG.search(text))
        if entry.get("sentBack"):
            _outcome(data, _key("unseen-done", place), not wrong, now)
        elif wrong and not entry.get("looked"):
            _learn(data, "unseen-done", place,
                   f"{', '.join(entry['files'])} passed its checks unseen and the person said it looked wrong.", now)

    if enabled() and root and path_for(root).is_file():
        _change(root, work)


# --------------------------------------------------------------------------- the words added to a turn

def turn_lines(root, folder, message: str, *, now: float | None = None) -> list[str]:
    """Reminders for this message, only where a lesson matches what it asks for."""
    now = time.time() if now is None else now
    text = str(message)[:4000]
    place = _project(folder)
    wanted = []
    if _MAKING.search(text):
        wanted.append("remade-file")
    if _WORK.search(text) and _SEEN_WORK.search(text):
        wanted.append("unseen-done")
    if not wanted or not lessons(root):
        return []

    def work(data):
        out = []
        for kind in wanted:
            if row := _current(data, kind, place, now):
                data["watch"]["lastUsedLesson"] = _key(kind, place)
                out.append(line(row))
        return out

    return _change(root, work) or []
