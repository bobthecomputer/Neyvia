"""What the browser keeps of the pages an agent worked on, and for how long.

The person clearing a profile's history also clears what LAYA learned on the sites it listed.
A decision keeps LAYA's answer and digests of what it was about, never the page. A finished task keeps how it ended, how
long it took and which control each step used; the newest KEPT files stay, for DAYS days. A private tab leaves nothing.
Older versions kept whole pages, of private tabs too: tidy() clears those once, at the first use.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit
import uuid

from .durability import atomic_write_json, atomic_write_text

log = logging.getLogger(__name__)
KEPT, DAYS = 200, 30              # receipts and task files
LESSONS, LESSON_DAYS = 500, 180   # remembered steps; with more of them, learning one more takes longer
STEPS = "scene:drive:browser"     # LAYA's name for remembered browser steps
PAGE_DONE = '"domain":"hook:page_done"'  # what a finished task taught LAYA, as its row has it
PRIVATE = "This is a private tab: LAYA is not asked about it, and nothing from it is kept"


def private_answer(tab_id):
    return {"ok": True, "available": False, "status": "private_tab", "tabId": tab_id, "decision": None, "selected_action": None,
            "browser_policy": {"policy": "escalate", "reason": "private_tab"}, "reason": PRIVATE}


def decide(service, args, *, owner=False):
    """Ask LAYA about a page. The caller wrote the context itself, so its text counts as spared for no model."""
    from .laya_service import browser_decide
    with service.lock:
        tab = service.tab(args)
        if tab.get("private"):
            return private_answer(tab["id"])
    return browser_decide(service, {**args, "claims": False}, owner=owner)


def keep_answer(service, args, result):
    """The receipt of one answer: which page, question and context it was about, as digests, and what LAYA answered."""
    from .laya_client.contracts import digest
    decision, question = result["decision"], args.get("question", "page_changed")
    path = service.directory / "answers" / (uuid.uuid4().hex + ".json")
    atomic_write_json(path, {
        "schema": "neyvia.browser-decision.v2", "tabId": args["tabId"], "at": time.time(), "decisionId": decision["decision_id"],
        "question": question if isinstance(question, str) else digest(question), "context": digest(args.get("context", {})),
        "projection": digest(service.projection(args["tabId"])), "endpoint": service.laya_client.hook.endpoint,
        "response": digest(decision),
        "answers": {key: {field: row.get(field) for field in ("answer", "policy", "confidence")}
                    for key, row in (decision.get("answers") or {}).items()}})
    trim(path.parent)
    return path


def task_folder(service, tab):
    """Where a task's files go. A private tab's own folder is deleted with the tab, and after a crash at the next start."""
    return service.directory / "private" / tab["id"] / "tasks" if tab.get("private") else service.directory / "tasks"


def drive_receipt(summary):
    """A drive's step counts and what each step used, for a file. What was typed stays with the caller."""
    def shown(row):
        action = row.get("action")
        if isinstance(action, dict):
            row = {**row, "action": {key: action[key] for key in ("action", "verb", "target") if key in action}}
        return row
    return {**summary, "steps": [shown(row) for row in summary["steps"]]}


def task_receipt(result):
    """What stays of a finished browser task: never the page, the answer or what was filled in."""
    return {**{key: result[key] for key in ("ok", "status", "tabId", "steps", "modelCalls", "durationMs", "resumedFrom") if key in result},
            "drive": drive_receipt(result["drive"])}


def _files(folder):
    """The files and planner folders in `folder`, newest first; nothing through a link."""
    from .neyvia_browser import is_link
    if is_link(folder) or not os.path.isdir(folder):
        return []
    rows = []
    for path in Path(folder).iterdir():
        try:
            if not is_link(path) and re.fullmatch(r"[a-f0-9]{32}(-(task|handoff|resumed))?(\.json)?", path.name):
                rows.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return sorted(rows, key=lambda row: row[0], reverse=True)


def _delete(path):
    from .neyvia_browser import remove_owned_tree
    if path.is_dir():
        remove_owned_tree(path)
    else:
        try:
            path.unlink()
        except OSError:
            pass


def trim(folder, *, waiting=(), kept=KEPT, days=DAYS):
    """Keep the newest files of the last month, and whatever still waits for the person."""
    oldest = time.time() - days * 86400
    for index, (written, path) in enumerate(_files(folder)):
        if (index >= kept or written < oldest) and path.name[:32] not in waiting:
            _delete(path)


def trim_tasks(service):
    with service.lock:
        waiting = {(tab.get("ownerTask") or {}).get("taskId") for tab in service.state["tabs"]}
    trim(service.directory / "tasks", waiting=waiting)


def forget_work(service, sites=()):
    """The person cleared their history: what agents noted about pages goes with it, except work that waits for them.
    `sites`: the origins that history listed; what LAYA learned there goes too."""
    with service.lock:
        waiting = {(tab.get("ownerTask") or {}).get("taskId") for tab in service.state["tabs"]}
    trim(service.directory / "tasks", waiting=waiting, kept=0)
    trim(service.directory / "answers", kept=0)
    try:
        _forget_lessons(_lessons_file(service), set(sites))
        _forget_typed(service.root)
    except (OSError, ValueError, sqlite3.Error):
        log.warning("What LAYA learned on the cleared sites could not be removed now")


def site(url):
    """The origin a lesson is filed under (browser_drive.begin)."""
    parts = urlsplit(str(url or ""))
    return parts.scheme + "://" + parts.netloc


def _forget_lessons(path, sites):
    """Remove the steps and finished pages LAYA learned on these sites. A running LAYA drops them when it reads the
    markers; the rows themselves are wiped."""
    if not sites or not path.exists():
        return
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute("PRAGMA secure_delete=ON")
        gone = {}
        for seq, raw in db.execute("SELECT id,body FROM events WHERE instr(body, ?) OR instr(body, ?)",
                                   (f'"domain":"{STEPS}"', PAGE_DONE)):
            row = json.loads(raw)
            about = row.get("input") if isinstance(row.get("input"), dict) else {}
            page = about.get("page") if isinstance(about.get("page"), dict) else {}
            if (about.get("scope") if row.get("domain") == STEPS else site(page.get("url"))) in sites:
                gone[seq] = row["source"]
        if gone:
            with db:
                db.executemany("INSERT INTO events(body) VALUES (?)", [(json.dumps(
                    {"at": time.time(), "kind": "forget", "source": source}, separators=(",", ":")),) for source in dict.fromkeys(gone.values())])
                db.executemany("DELETE FROM events WHERE id=?", [(seq,) for seq in gone])
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    finally:
        db.close()


def _forget_typed(root):
    """Earlier versions wrote what an agent typed, and the page's answer, into LAYA's ledger too. Its counts stay."""
    from .laya_ledger import _LOCK
    path = Path(root) / ".neyvia/laya/decisions.jsonl"
    with _LOCK:
        if not path.exists():
            return
        lines, changed = path.read_text(encoding="utf-8").split("\n"), False
        for index, line in enumerate(lines):
            if '"browser.drive"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            action = row.get("action")
            if row.get("path") == "browser.drive" and isinstance(action, dict) and {"value", "expect"} & set(action):
                row["action"] = {key: value for key, value in action.items() if key not in {"value", "expect"}}
                lines[index], changed = json.dumps(row, ensure_ascii=False), True
        if changed:
            atomic_write_text(path, "\n".join(lines))


def _cleared(service):
    return service.directory / "older-pages-cleared.json"


def tidy_soon(service):
    """At the first use of the browser, beside the caller: nobody waits for it."""
    if any((service.directory / name).exists() for name in ("decisions", "tasks", "answers")) or _lessons_file(service).exists():
        threading.Thread(target=tidy, args=(service, time.time()), name="browser-tidy", daemon=True).start()
        return
    try:  # a new installation: there is nothing older, now or later
        atomic_write_json(_cleared(service), {"at": time.time(), "files": []})
    except OSError:
        pass


def tidy(service, before):
    """`before`: only files older than this belong to an earlier run."""
    from .neyvia_browser import remove_owned_tree
    try:
        note = _cleared(service)
        done = json.loads(note.read_text(encoding="utf-8")) if note.exists() else {"before": before, "files": []}
        if "at" not in done:
            remove_owned_tree(service.directory / "decisions")  # whole pages, and nothing ever learned from them
            gone = _older_private_tasks(service, done["before"])
            # Neyvia may be closed at any moment, so the names come first: the lessons from these files still have to go.
            done["files"] = sorted({*done["files"], *(path.name for path in gone if not path.is_dir())})
            atomic_write_json(note, done)
            for path in gone:
                _delete(path)
            atomic_write_json(note, {"at": time.time(), "files": done["files"]})
        _tidy_lessons(_lessons_file(service), set(done["files"]))
        trim_tasks(service)
        trim(service.directory / "answers")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        pass  # the next start tries again


def _older_private_tasks(service, before):
    """Older versions kept these files for private tabs too, without saying so. Only a page of the background browser, or
    of a tab that is open or in the history, is surely not private: any other has to go, and so do the planner folders,
    which name no tab. A handoff that stays is kept without its page."""
    with service.lock:
        known = {tab["id"] for tab in service.state["tabs"] if not tab.get("private")} | {
            row.get("tabId") for row in service.state["history"]}
    gone = []
    for written, path in _files(service.directory / "tasks"):
        if written >= before:
            continue
        if path.is_dir():
            gone.append(path)
            continue
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            value = {}
        page = value.get("observation") or {}
        if value.get("tabId") not in known and "scrollPosition" not in page:  # only the background browser gives that
            gone.append(path)
        elif page and not path.name.endswith("-task.json"):
            atomic_write_json(path, {key: row for key, row in value.items() if key != "observation"})
    return gone


def _lessons_file(service):
    return service.root / ".neyvia/laya/instant.sqlite"


def _tidy_lessons(path, gone_files):
    """Remove from LAYA's lessons what no later page can match, what may have come from a private tab, and the oldest.

    A remembered step used to hold the page itself; now it holds a digest, so the older ones can never match again. A
    lesson names the task file it was learned from: with a file in `gone_files` it goes too. SQLite wipes the rows."""
    if not path.exists():
        return
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute("PRAGMA secure_delete=ON")
        gone, steps, oldest = {}, 0, time.time() - LESSON_DAYS * 86400
        for seq, raw in db.execute("SELECT id,body FROM events WHERE instr(body, ?) OR instr(body, ?) ORDER BY id DESC",
                                   (f'"domain":"{STEPS}"', PAGE_DONE)):
            row = json.loads(raw)
            if row.get("domain") == STEPS:
                steps += 1
                if "state" in row["input"] or steps > LESSONS or row.get("at", 0) < oldest:
                    gone[seq] = row["source"]
            elif re.split(r"[\\/]", str(row.get("source")))[-1] in gone_files:
                gone[seq] = row["source"]
        if not gone:
            return
        with db:
            last = db.execute("SELECT max(id) FROM events").fetchone()[0]
            if last in gone:  # LAYA counts on from the last number, so that row stays, emptied
                db.execute("UPDATE events SET body=? WHERE id=?", (json.dumps(
                    {"at": time.time(), "kind": "forget", "source": gone.pop(last)}, separators=(",", ":")), last))
            db.executemany("DELETE FROM events WHERE id=?", [(seq,) for seq in gone])
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    finally:
        db.close()
