"""The light overseer of a pack: the sessions one chat started with helper.start (a team's members too).

It is this code, not a model. It looks every few seconds and calls a model only when a session ends, fails or is stuck:
one short message to the chat that started the pack, after that chat's own turn ended. It never stops a session.

- Two or more sessions of one chat are a pack, with a card of its own (view) and one recap with pictures at the end.
- Two writers never share a folder and branch: the second one is refused at helper.start.
- A start waits (status "held") while the disk is low, a plan is nearly used up, the folder does not answer or the app
  did not answer. It starts by itself, once, when that clears. One held or blocked session never holds the others.
- What only the person can clear is shown as the single thing that waits.
- Usage is always said as used and left ("93% used, 7% left"): a bare percentage was read the wrong way round.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

TICK_SECONDS = 20
PLAN_HOLD_PERCENT = 90       # a new session waits once a plan window is this full
STUCK_SECONDS = 600          # running with no activity, as jobs.STALL_SECONDS
PROBE_SECONDS = 5            # a folder that does not list itself in this long does not answer
RETRY_SECONDS = (60, 300, 900)  # tries again for a start the app did not answer
BATCH_SECONDS = 600          # sessions this close together belong to one pack
FINAL = {"completed", "failed", "stopped"}
APP_WORDS = {"codex": "Codex", "claude-code": "Claude Code", "opencode": "OpenCode", "neyvia": "Neyvia"}
# A start the app never answered. "may have reached" says the provider could have it: that one is never sent again here.
_NO_ANSWER = re.compile(r"could not start within \d+ seconds|did not finish starting|did not answer|not responding|"
                        r"app_server_backoff|timed out", re.I)
_SKIP = {".git", "node_modules", "dist", "build", "__pycache__", ".venv", ".agent_control", ".neyvia", "out", "target"}
_lock = threading.RLock()


def words(used) -> str:
    """One percentage of a plan, said both ways."""
    used = max(0, min(100, round(float(used))))
    return f"{used}% used, {100 - used}% left"


def _now() -> str:
    from .ui_command_bus import now
    return now()


def _age(stamp) -> float:
    try:
        return time.time() - datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")


def _minutes(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    return f"{minutes} minute{'' if minutes == 1 else 's'}" if minutes < 90 else f"{minutes // 60} hours"


def _clock(stamp) -> str:
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return when.strftime("%H:%M" if when.date() == datetime.now().astimezone().date() else "%A %H:%M")


# -- the folder ------------------------------------------------------------------------------------

_probes: dict[str, threading.Thread] = {}


def _list_folder(folder: str) -> None:
    with os.scandir(folder) as entries:
        next(entries, None)


def probe(folder, seconds: float | None = None) -> bool:
    """Whether the folder answers. macOS can leave a read of Documents waiting for as long as the Mac is locked, so the
    read runs beside and is given ``seconds``; while one read of a folder still waits, no second one is started."""
    if not folder:
        return True
    key = str(folder)
    with _lock:
        waiting = _probes.get(key)
        if waiting is not None and waiting.is_alive():
            return False
        failed: list[BaseException] = []

        def read():
            try:
                _list_folder(key)
            except FileNotFoundError:
                pass  # a folder that is not there answers; helper.start says it is missing
            except OSError as exc:
                failed.append(exc)

        thread = threading.Thread(target=read, name="overseer-folder", daemon=True)
        _probes[key] = thread
        thread.start()
    thread.join(PROBE_SECONDS if seconds is None else seconds)
    return not thread.is_alive() and not failed


def checkout(folder) -> tuple[str, str]:
    """(the checkout, its branch) a folder belongs to, read from .git without running git. Outside Git: (folder, "")."""
    path = Path(folder).resolve()
    for place in (path, *path.parents):
        mark = place / ".git"
        try:
            if mark.is_file():
                mark = (place / mark.read_text(encoding="utf-8").strip().removeprefix("gitdir:").strip()).resolve()
            elif not mark.is_dir():
                continue
            head = (mark / "HEAD").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        return os.path.normcase(str(place)), head.removeprefix("ref: refs/heads/")
    return os.path.normcase(str(path)), ""


def _same_place(first, second) -> bool:
    one, two = checkout(first), checkout(second)
    if one[1] or two[1]:
        return one == two
    a, b = Path(one[0]), Path(two[0])
    return a == b or a in b.parents or b in a.parents


def all_records(root) -> list[dict]:
    from .neyvia_helpers import _bus
    with _bus(root).connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'helper:%'").fetchall()
    return [json.loads(value) for (value,) in rows]


def writes(record: dict) -> bool:
    return record.get("permissionMode") not in (None, "read-only")


def writer_clash(root, record: dict, broker=None) -> dict | None:
    """Another session that changes files in this record's folder and branch now, or is about to by itself. One that waits
    for the person does not count: it must not stop the others."""
    from .neyvia_helpers import ENDED, refresh
    folder = record.get("folder")
    if not writes(record) or not folder:
        return None
    for other in all_records(root):
        if (other["id"] == record.get("id") or not writes(other) or not other.get("folder") or other.get("status") in ENDED
                or other.get("status") == "held" and other.get("holdCode") in {"approval", "unsure", "writer"}
                or record.get("team") and other.get("team") == record["team"]):  # one team shares its folder by its board
            continue
        if _age(other.get("updatedAt")) > 86400:
            continue  # nothing wrote this record for a day: it is not at work
        try:
            if not probe(other["folder"]) or not _same_place(folder, other["folder"]):
                continue
        except OSError:
            continue
        if broker is not None and other.get("status") != "held":
            other = refresh(broker, root, other)  # a record nobody read lately may have ended
            if other.get("status") in ENDED:
                continue
        return other
    return None


def clash_words(record: dict, other: dict) -> str:
    branch = checkout(record["folder"])[1]
    return (f"\u201c{other.get('title')}\u201d already changes files in {other.get('folder')}"
            + (f" on branch {branch}" if branch else "") + ".")


# -- what a start waits for ------------------------------------------------------------------------

def _disk_free(path) -> int:
    return shutil.disk_usage(path).free


def floor_gb(root) -> float:
    from .neyvia_helpers import _bus
    from .nightshift_resources import DEFAULTS
    saved = _bus(root).get("nightshift.resources", {}) or {}
    value = saved.get("minFreeGb", DEFAULTS["minFreeGb"])
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else float(DEFAULTS["minFreeGb"])


def _plan_rows(root) -> list[dict]:
    from .usage_report import _plans
    return _plans(Path(root))[0]


def plan_hold(root, app: str) -> str:
    """Why a new session of this app waits for its plan, or "". A plan that says nothing holds nothing: several apps
    report a window only while it limits them."""
    try:
        rows = [row for row in _plan_rows(root) if row.get("app") == app and not row.get("stale")]
    except Exception:  # noqa: BLE001 - an unreadable plan never stops a start
        log.warning("plan limits could not be read", exc_info=True)
        return ""
    for row in rows:
        used, rejected = row.get("usedPercent"), row.get("status") == "rejected"
        known = isinstance(used, (int, float)) and not isinstance(used, bool)
        if not rejected and not (known and used >= PLAN_HOLD_PERCENT):
            continue
        window = row.get("label") or str(row.get("window") or "plan").replace("seven_day", "weekly").replace("five_hour", "5-hour")
        resets = _clock(row.get("resetsAt"))
        return (f"The {APP_WORDS.get(app, app)} {window} limit is " + (words(used) if known else "reached") +
                (f". It resets at {resets}." if resets else "."))
    return ""


def hold_for(root, app: str, folder) -> tuple[str, str] | None:
    """(code, words) for what keeps a session from starting now, or None."""
    if folder and not probe(folder):
        return "folder", (f"The folder {folder} does not answer. If the Mac is locked, unlock it; if a question about "
                          "access to the folder is open, answer it.")
    try:
        free, floor = _disk_free(folder if folder and os.path.isdir(folder) else root) / 1024 ** 3, floor_gb(root)
    except OSError:
        free = floor = 0.0
    if free < floor:
        return "disk", f"Only {free:.0f} GB of disk is free. New sessions wait until there are {floor:.0f} GB."
    if why := plan_hold(root, app):
        return "plan", why
    return None


def hold(root, record: dict, code: str, why: str, **extra) -> dict:
    from .neyvia_helpers import save
    return save(root, {**record, "status": "held", "holdCode": code, "holdReason": why,
                       "heldAt": record.get("heldAt") or _now(), **extra})


def no_answer(record: dict, error: str) -> dict | None:
    """The held form of a start the app did not answer, or None when it failed for another reason or had begun."""
    session = str(record.get("sessionId") or "")
    if not _NO_ANSWER.search(error or "") or session and "pending" not in session:
        return None
    attempts = int(record.get("attempts") or 0) + 1
    app = APP_WORDS.get(record.get("app"), record.get("app"))
    kept = {key: value for key, value in record.items() if key not in ("runId", "sessionId", "error", "endedAt", "result")}
    kept.update(attempts=attempts, failedRunId=record.get("runId"), status="held")
    if "may have reached" in error:
        return {**kept, "holdCode": "unsure", "heldAt": _now(), "unsure": True,
                "holdReason": f"{app} did not finish starting this, and it may have got the message. Look in {app} before starting it again."}
    if attempts > len(RETRY_SECONDS):
        return {**record, "status": "failed", "error": f"{app} did not answer {attempts} times. {error}", "endedAt": _now()}
    return {**kept, "holdCode": "hang", "heldAt": _now(), "nextTryAt": time.time() + RETRY_SECONDS[attempts - 1],
            "holdReason": f"{app} did not answer. This one start is kept and tried again by itself."}


# -- starting what waited --------------------------------------------------------------------------

def release(service, record: dict, *, asked_again: bool = False) -> dict:
    """Start a held session once what it waits for has cleared; otherwise say what it waits for now. The person's say is
    asked again here, so a start that was held for anything else still needs whatever it needed. ``asked_again``: the chat
    sent this start once more, which Danger mode answers like any other start, also while its card is still open."""
    from . import agent_starts
    from . import neyvia_helpers as helpers
    from .neyvia_workspace_tools import danger_mode
    root = service.bus.root
    with _lock:
        record = helpers.load(root, record["id"])
        code = record.get("holdCode")
        if record.get("status") != "held" or code == "unsure":
            return record
        if code == "hang" and time.time() < float(record.get("nextTryAt") or 0):
            return record
        if code == "approval" and record.get("approvalId"):
            bus = service.owner_bus() if hasattr(service, "owner_bus") else service.bus
            if not (bus.get("approval:" + str(record["approvalId"]), {}) or {}).get("resolvedAt") and not (asked_again and danger_mode(bus.root)):
                return record

        def waits(code: str, why: str, **extra) -> dict:
            same = (record.get("holdCode"), record.get("holdReason")) == (code, why) and not extra
            return record if same else hold(root, record, code, why, **extra)

        def failed(why: str) -> dict:
            return helpers.save(root, {**record, "status": "failed", "error": why, "endedAt": _now()})

        folder = record.get("folder")
        if found := hold_for(root, record["app"], folder):
            return waits(*found)
        from .connected_sessions.broker import broker_for
        broker = broker_for(root, service.backend)
        try:
            folder = str(service.safe_path(folder)) if folder else folder
            level, known = helpers.parent_level(broker, record["mainChatId"])
            refusal = None
            if not record.get("paidOk") and not record.get("ownerOk"):
                refusal = agent_starts.ask_paid(service, broker, record["mainChatId"], record["app"], record.get("model"), record["brief"])
                if not refusal:
                    record = helpers.save(root, {**record, "paidOk": True, "folder": folder})
            by_danger: list = []
            if not record.get("ownerOk"):  # the owner's click on the start card already covered folder and level
                refusal = refusal or helpers.needs_yes(service, broker, record["mainChatId"], folder, record["permissionMode"], level,
                                                        {"brief": record["brief"][:400]}, by_danger, level_known=known)
        except (OSError, ValueError) as exc:
            return failed(str(exc)[:500])
        if refusal and refusal.get("status") == "denied":
            return failed("You said no to this session.")
        if refusal:
            return waits("approval", "Waits for your yes before it starts.", approvalId=refusal.get("approvalId"))
        if other := writer_clash(root, {**record, "folder": folder}, broker):
            return waits("writer", clash_words({**record, "folder": folder}, other) + " This one starts when that one ends.")
        if by_danger and record["permissionMode"] == "full-access":
            from .danger_access import record as danger_record
            record = {**record, "lent": {"since": danger_record(root).get("changedAt"), "own": level}}
        attempts = int(record.get("attempts") or 0)
        fresh = {key: value for key, value in record.items()
                 if key not in ("holdCode", "holdReason", "heldAt", "nextTryAt", "approvalId")}
        fresh.update(status="starting", folder=folder, startedAt=_now(),
                     **({"runRequestId": f"{record['requestId']}:r{attempts}"} if attempts else {}))
        helpers.save(root, fresh)
    try:
        started = (helpers._start_cli if fresh.get("where") == "cli" else helpers._start_chat)(service, broker, fresh)
    except Exception as exc:  # noqa: BLE001 - said on the card
        return helpers.save(root, no_answer(fresh, str(exc)) or {**fresh, "status": "failed", "error": str(exc)[:500], "endedAt": _now()})
    if started.get("status") == "failed" and (again := no_answer(started, str(started.get("error") or ""))):
        started = helpers.save(root, again)
    return started


# -- packs -----------------------------------------------------------------------------------------

def _packs(root) -> list[dict]:
    from .neyvia_helpers import _bus
    with _bus(root).connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'pack:%'").fetchall()
    return sorted((json.loads(value) for (value,) in rows), key=lambda row: row.get("startedAt") or "")


def _save_pack(root, pack: dict) -> dict:
    from .neyvia_helpers import _bus
    _bus(root).put("pack:" + pack["id"], pack)
    return pack


def joined(service, record: dict) -> dict | None:
    """Put a new session in its chat's pack. The second one close to the first makes the pack."""
    from .neyvia_helpers import ENDED, helpers_of
    root, parent = service.bus.root, record["mainChatId"]
    pack, new = None, False
    with _lock:
        pack = next((row for row in _packs(root) if row["mainChatId"] == parent and row["state"] == "open"), None)
        if pack is None:
            batch = [row for row in helpers_of(root, parent)
                     if row.get("status") not in ENDED or _age(row.get("startedAt")) < BATCH_SECONDS]
            if len(batch) >= 2:
                pack, new = {"id": uuid.uuid4().hex[:12], "mainChatId": parent, "members": [row["id"] for row in batch],
                             "state": "open", "startedAt": _now(), "told": [], "pending": [], "wakes": [],
                             "pictures": {"before": [], "after": []}}, True
                _save_pack(root, pack)
        elif record["id"] not in pack["members"]:
            _save_pack(root, {**pack, "members": [*pack["members"], record["id"]]})
    if new:
        threading.Thread(target=_take_pictures, args=(root, pack["id"], "before"), name="overseer-before", daemon=True).start()
    if getattr(service, "wake", None) is not None:
        service.wake.set()  # the timer may be asleep with nothing to watch
    return pack


def _members(root, pack: dict) -> list[dict]:
    from .neyvia_helpers import load
    rows = []
    for helper_id in pack["members"]:
        try:
            rows.append(load(root, helper_id))
        except ValueError:
            continue
    return rows


def _last_activity(broker, record: dict) -> str | None:
    from .neyvia_helpers import _newest_run
    try:
        run = _newest_run(broker, record)
    except Exception:  # noqa: BLE001
        return None
    return run.get("lastActivityAt") or run.get("updatedAt") or run.get("startedAt")


def trouble(broker, record: dict) -> tuple[str, str] | None:
    """("waits", words) for the person's answer, ("stuck", words) for no progress, else None."""
    status = record.get("status")
    if status in ("waiting_approval", "waiting_input"):
        asks = (record.get("waitingFor") or {}).get("asks") or ""
        return "waits", ("waits for your approval" if status == "waiting_approval" else "waits for your answer") + (f": {asks[:160]}" if asks else "")
    if status == "held" and record.get("holdCode") in ("approval", "unsure", "folder", "disk"):
        return "waits", record.get("holdReason") or "waits for you"
    if status == "running":
        if record.get("folder") and not probe(record["folder"]):
            return "stuck", f"its folder {record['folder']} does not answer. If the Mac is locked, unlock it."
        if record.get("where") != "cli":
            seen = _last_activity(broker, record)
            if seen and _age(seen) > STUCK_SECONDS:
                return "stuck", f"no activity for {_minutes(_age(seen))}"
    return None


def waiting_thing(rows: list[dict], troubles: dict) -> dict | None:
    """The one thing only the person can clear: an approval first, then a question, an unsure start, a folder, the disk."""
    order = {"waiting_approval": 0, "approval": 0, "waiting_input": 1, "unsure": 2, "folder": 3, "disk": 4}
    found = []
    for row in rows:
        kind = row.get("holdCode") if row.get("status") == "held" else row.get("status")
        trouble_row = troubles.get(row["id"])
        if kind == "running" and trouble_row and "does not answer" in trouble_row[1]:
            kind = "folder"
        if kind in order:
            found.append((order[kind], str(row.get("heldAt") or row.get("startedAt")), row,
                          trouble_row[1] if trouble_row else row.get("holdReason") or ""))
    if not found:
        return None
    _, since, row, text = sorted(found, key=lambda item: item[:2])[0]
    return {"helperId": row["id"], "title": row.get("title"), "words": text, "since": since,
            "sessionId": row.get("sessionId"), "more": len(found) - 1}


# -- usage -----------------------------------------------------------------------------------------

def tokens(root, broker, record: dict) -> int | None:
    """What one session used, from Usage's own scan of the transcripts, else the last run's own count."""
    session = str(record.get("sessionId") or "")
    native = session.rsplit(":", 1)[-1]
    if native and "pending" not in session:
        from .usage_report import overview_usage
        try:
            found = overview_usage(Path(root))["sessionNewTokens"]
        except Exception:  # noqa: BLE001
            found = {}
        total = sum(value for stem, value in found.items() if stem == native or stem.endswith("-" + native))
        if total:
            return total
    if record.get("runId"):
        try:
            used = broker.get_run(record["runId"]).get("usage") or {}
        except Exception:  # noqa: BLE001
            return None
        total = sum(int(used.get(key) or 0) for key in ("inputTokens", "outputTokens"))
        return total or None
    return None


def plan_lines(root, apps) -> list[str]:
    try:
        rows = _plan_rows(root)
    except Exception:  # noqa: BLE001
        rows = []
    lines = []
    for row in rows:
        if row.get("app") in apps and isinstance(row.get("usedPercent"), (int, float)):
            window = row.get("label") or str(row.get("window") or "").replace("seven_day", "weekly").replace("five_hour", "5-hour")
            lines.append(f"{APP_WORDS.get(row['app'], row['app'])} {window}: {words(row['usedPercent'])}"
                         + (" (old reading)" if row.get("stale") else ""))
    # A missing line reads as "plenty left", so an app with no reading says so.
    read = {row.get("app") for row in rows if isinstance(row.get("usedPercent"), (int, float))}
    lines += [f"{APP_WORDS.get(app, app)}: plan not read yet" for app in sorted(set(apps) - read - {None, "neyvia"})]
    return lines


# -- pictures --------------------------------------------------------------------------------------

def folder_files(folder, limit: int = 2000) -> dict[str, list]:
    """relative path -> [size, changed at] of a folder's own files."""
    found = {}
    for here, folders, files in os.walk(folder):
        folders[:] = sorted(name for name in folders if name not in _SKIP and not name.startswith("."))
        for name in sorted(files):
            if name.startswith("."):
                continue
            path = os.path.join(here, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            found[os.path.relpath(path, folder).replace(os.sep, "/")] = [stat.st_size, stat.st_mtime_ns]
            if len(found) >= limit:
                return found
    return found


def files_picture(title: str, files: dict, before: dict | None = None) -> str:
    """A drawn picture of a folder: its files, and in the "after" one which are new, changed or gone."""
    new = [name for name in files if before is not None and name not in before]
    changed = [name for name in files if before is not None and name in before and files[name] != before[name]]
    gone = [name for name in before or {} if name not in files]
    marked = [(name, "new") for name in new] + [(name, "changed") for name in changed] + [(name, "gone") for name in gone]
    rows = (marked + [(name, "") for name in sorted(files) if name not in new and name not in changed])[:14]
    total = f"{len(files)} file{'' if len(files) == 1 else 's'}"
    head = total if before is None else f"{total}: {len(new)} new, {len(changed)} changed, {len(gone)} gone"
    colour = {"new": "#1d7a46", "changed": "#9a6200", "gone": "#a32c2c", "": "#4a5058"}
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="480" height="{92 + 24 * max(1, len(rows))}" '
             'font-family="-apple-system,Segoe UI,sans-serif">',
             '<rect width="100%" height="100%" rx="12" fill="#fbfaf6" stroke="#d8d3c4"/>',
             f'<text x="20" y="34" font-size="18" font-weight="700" fill="#1f2328">{html.escape(title)}</text>',
             f'<text x="20" y="58" font-size="13" fill="#4a5058">{html.escape(head)}</text>']
    for index, (name, mark) in enumerate(rows or [("no files yet", "")]):
        y = 88 + 24 * index
        short = name if len(name) <= 52 else "\u2026" + name[-51:]
        lines.append(f'<text x="20" y="{y}" font-size="13" fill="{colour[mark]}">{html.escape(short)}</text>')
        if mark:
            lines.append(f'<text x="460" y="{y}" font-size="12" text-anchor="end" font-weight="700" fill="{colour[mark]}">{mark}</text>')
    return "\n".join([*lines, "</svg>"])


def _capture(page: str, out: Path) -> None:
    """A screenshot of the folder's page by this computer's own browser, hidden (installed_browser.py)."""
    from .installed_browser import sync_playwright
    with sync_playwright() as play:
        browser = play.chromium.launch()
        try:
            tab = browser.new_page(viewport={"width": 960, "height": 600})
            tab.goto(Path(page).resolve().as_uri(), wait_until="load", timeout=15000)
            tab.screenshot(path=str(out), timeout=15000)
        finally:
            browser.close()


def _picture_folder(root, pack_id: str) -> Path:
    path = Path(root) / ".agent_control" / "packs" / pack_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _take_pictures(root, pack_id: str, side: str) -> None:
    """One picture per folder the pack works in: its page when it has one, else a drawing of its files."""
    from .neyvia_helpers import _bus
    pack = _bus(root).get("pack:" + pack_id)
    if not pack:
        return
    store, taken = _picture_folder(root, pack_id), []
    folders = list(dict.fromkeys(row["folder"] for row in _members(root, pack) if row.get("folder")))
    if side == "after":  # the same folders as before, so each picture has its pair
        folders = [row["folder"] for row in (pack.get("pictures") or {}).get("before") or []] or folders
    for folder in folders[:3]:
        if not probe(folder):
            continue
        title = f"{side.title()}: {Path(folder).name}"
        mark = hashlib.sha1(folder.encode("utf-8")).hexdigest()[:10]
        saved = store / f"files-{mark}.json"
        try:
            files = folder_files(folder)
            before = json.loads(saved.read_text(encoding="utf-8")) if side == "after" and saved.is_file() else None
            if side == "before":
                saved.write_text(json.dumps(files), encoding="utf-8")
            page = Path(folder) / "index.html"
            target = store / f"{side}-{mark}.png"
            if page.is_file():
                try:
                    _capture(str(page), target)
                except Exception:  # noqa: BLE001 - no browser here: the drawing says it instead
                    log.info("no screenshot of %s", page, exc_info=True)
            if not target.is_file():
                target = store / f"{side}-{mark}.svg"
                target.write_text(files_picture(title, files, before), encoding="utf-8")
            taken.append({"folder": folder, "file": target.name, "title": title})
        except OSError:
            log.warning("no %s picture of %s", side, folder, exc_info=True)
    with _lock:
        pack = _bus(root).get("pack:" + pack_id) or pack
        _save_pack(root, {**pack, "pictures": {**pack.get("pictures", {}), side: taken}})


def _picture_data(root, pack: dict) -> dict:
    result = {}
    for side, rows in (pack.get("pictures") or {}).items():
        shown = []
        for row in rows:
            path = _picture_folder(root, pack["id"]) / row["file"]
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            kind = "image/svg+xml" if path.suffix == ".svg" else "image/png"
            shown.append({"title": row["title"], "src": f"data:{kind};base64,{base64.b64encode(raw).decode('ascii')}"})
        result[side] = shown
    return result


# -- waking the chat that started the pack ---------------------------------------------------------

def _send(service, broker, parent: str, text: str, request_id: str) -> bool:
    """One message to the chat that started the pack. False while its own turn runs: it is sent after."""
    if ":mod_" in parent:  # an outside chat reads its inbox
        cid = "mod_" + parent.rsplit("mod_", 1)[1]
        service.backend.conversation_store.append_turn(cid, role="user", content=text, source="overseer")
        return True
    from .connected_sessions.authors import automation
    from .connected_sessions.runs import ACTIVE_STATES
    from .danger_access import same_settings
    run = (broker.store.latest_many([parent]) or {}).get(parent) or {}
    if run.get("state") in ACTIVE_STATES:
        return False
    options = {key: value for key, value in same_settings(broker, run).items() if value}
    broker.send(parent, text, request_id, options, quiet=True, sender=automation("overseer"))
    return True


def _event(root, broker, record: dict, found: tuple[str, str] | None) -> tuple[str, str] | None:
    """(key, line) when this session ended, failed or is stuck."""
    from .neyvia_helpers import STOPPED_BY_PARENT
    status, name = record.get("status"), f"\u201c{record.get('title')}\u201d"
    if status in FINAL:
        if record.get("collectedAt") or status == "stopped" and str(record.get("stopReason") or "").startswith(STOPPED_BY_PARENT):
            return None
        said = " ".join(str(record.get("result") or record.get("error") or "").split())[:200]
        word = {"completed": "finished", "failed": "failed", "stopped": "was stopped"}[status]
        return f"{record['id']}:{status}", f"{name} {word}." + (f" {said}" if said else "")
    if found:
        return f"{record['id']}:{found[0]}", f"{name}: {found[1]}"
    return None


def _close(service, broker, pack: dict, rows: list[dict]) -> dict:
    root = service.bus.root
    _take_pictures(root, pack["id"], "after")
    from .neyvia_helpers import _bus
    pack = {**pack, "pictures": (_bus(root).get("pack:" + pack["id"]) or pack).get("pictures")}
    done = sum(row.get("status") == "completed" for row in rows)
    recap = {"lead": f"{done} of {len(rows)} sessions finished.",
             "rows": [{"title": row.get("title"), "status": row.get("status"), "app": APP_WORDS.get(row.get("app"), row.get("app")),
                       "result": " ".join(str(row.get("result") or row.get("error") or "").split())[:200],
                       "tokens": tokens(root, broker, row)} for row in rows],
             "plans": plan_lines(root, {row.get("app") for row in rows})}
    return {**pack, "state": "done", "endedAt": _now(), "recap": recap, "waiting": None}


def recap_text(pack: dict) -> str:
    recap = pack["recap"]
    lines = [recap["lead"]] + [f"- {row['title']}: {row['status']}"
                               + (f", {row['tokens']:,} tokens" if row.get("tokens") else "")
                               + (f". {row['result']}" if row.get("result") else "") for row in recap["rows"]]
    return "\n".join([*lines, *recap["plans"]])


def _notify(root, pack: dict, thing: dict | None) -> None:
    """Tell the person about a thing only they can clear, once. Approval cards and questions have their own notice."""
    from .neyvia_notify import notifier, raise_attention, route
    ref = "pack:" + pack["id"]
    try:
        if thing:
            raise_attention(root, "run", ref, "needs_you", "A pack waits on you", f"{thing['title']}: {thing['words']}",
                            route("run", chatSessionId=thing.get("sessionId") or pack["mainChatId"]))
        else:
            notifier(root).resolve(ref=ref)
    except Exception:  # noqa: BLE001 - the pack card still shows it
        log.warning("pack notice failed", exc_info=True)


def watch(service, pack: dict) -> dict:
    """One look at one open pack."""
    from .connected_sessions.broker import broker_for
    from . import neyvia_helpers as helpers
    root = service.bus.root
    broker = broker_for(root, service.backend)
    rows = [helpers.refresh(broker, root, row) for row in _members(root, pack)]
    troubles = {row["id"]: found for row in rows if (found := trouble(broker, row))}
    events = [event for row in rows if (event := _event(root, broker, row, troubles.get(row["id"])))]
    told, pending = set(pack.get("told") or []), list(pack.get("pending") or [])
    for key, line in events:
        if key not in told:
            told.add(key)
            pending.append([key, line])
    thing = waiting_thing(rows, troubles)
    # Approvals and questions already ring their own bell; the pack rings for what has none.
    silent = thing and any(row["id"] == thing["helperId"] and (row.get("holdCode") == "approval" or str(row.get("status")).startswith("waiting"))
                           for row in rows)
    before = pack.get("waiting") or {}
    if (thing or {}).get("helperId") != before.get("helperId") or (thing or {}).get("words", "")[:40] != before.get("words", "")[:40]:
        _notify(root, pack, None if silent else thing)
    pack = {**pack, "waiting": thing, "told": sorted(told), "pending": pending}
    if rows and all(row.get("status") in FINAL for row in rows):
        pack = _close(service, broker, pack, rows)
    ended = {f"{row['id']}:{row['status']}" for row in rows if row.get("status") in FINAL and row.get("collectedAt")}
    pending = [event for event in pack["pending"] if event[0] not in ended]  # the chat read it with helper.wait meanwhile
    if pending:
        working = sum(row.get("status") in ("starting", "running", "queued") for row in rows)
        text = "[Overseer] " + ("All sessions of your pack ended.\n" + recap_text(pack) if pack["state"] == "done" else
                                "\n".join(line for _, line in pending) +
                                f"\n{working} still working. Carry on with everything that does not depend on these.")
        request_id = f"overseer:{pack['id']}:{len(pack.get('wakes') or [])}"
        try:
            sent = _send(service, broker, pack["mainChatId"], text, request_id)
        except Exception:  # noqa: BLE001 - tried again at the next look
            log.warning("the overseer could not reach %s", pack["mainChatId"], exc_info=True)
            sent = False
        if sent:
            pack["wakes"] = [*(pack.get("wakes") or []), {"at": _now(), "events": [key for key, _ in pending], "text": text}][-50:]
            pending = []
    pack["pending"] = pending
    with _lock:
        from .neyvia_helpers import _bus
        current = _bus(root).get("pack:" + pack["id"]) or pack
        added = [member for member in current["members"] if member not in pack["members"]]
        if added:  # joined while this look ran: the pack stays open for it
            pack = {**pack, "members": [*pack["members"], *added], "state": "open", "endedAt": None}
        return _save_pack(root, pack)


def _unmade(record: dict) -> bool:
    """Admitted, but its chat is not made yet: the app may still turn out not to answer."""
    session = str(record.get("sessionId") or "")
    return (record.get("where") != "cli" and record.get("status") in ("starting", "running", "queued") and bool(record.get("runId"))
            and (not session or "pending" in session) and _age(record.get("startedAt")) < 86400)


def tick(service) -> float | None:
    """The workspace timer's part: seconds until the next look, or None when there is nothing to watch."""
    root = service.bus.root
    if not getattr(service, "backend", None):
        return None
    records = all_records(root)
    unmade = [row for row in records if _unmade(row)]  # looked at even when nobody asks, pack or not
    if unmade:
        from .connected_sessions.broker import broker_for
        from .neyvia_helpers import refresh
        broker = broker_for(root, service.backend)
        for row in unmade:
            try:
                refresh(broker, root, row)
            except Exception:  # noqa: BLE001 - one unreadable run never stops the look
                log.warning("start %s could not be read", row["id"], exc_info=True)
        records = all_records(root)
    held = sorted((row for row in records if row.get("status") == "held" and row.get("holdCode") != "unsure"),
                  key=lambda row: str(row.get("heldAt")))
    for row in held:
        try:
            release(service, row)
        except Exception:  # noqa: BLE001 - one that cannot start never holds the others
            log.warning("held session %s could not be looked at", row["id"], exc_info=True)
    open_packs = [pack for pack in _packs(root) if pack["state"] == "open" or pack.get("pending")]
    for pack in open_packs:
        try:
            watch(service, pack)
        except Exception:  # noqa: BLE001
            log.warning("pack %s could not be looked at", pack["id"], exc_info=True)
    return TICK_SECONDS if held or unmade or open_packs else None


def view(service, limit: int = 8) -> dict:
    """The packs for the Agents screen: newest first, open ones before finished ones."""
    from .connected_sessions.broker import broker_for
    root = service.bus.root
    broker = broker_for(root, service.backend)
    packs = sorted(_packs(root), key=lambda pack: (pack["state"] == "open", pack.get("startedAt") or ""), reverse=True)[:limit]
    shown = []
    for pack in packs:
        rows = _members(root, pack)
        sessions = []
        for row in rows:
            used = tokens(root, broker, row)
            sessions.append({"id": row["id"], "title": row.get("title"), "app": APP_WORDS.get(row.get("app"), row.get("app")),
                             "status": row.get("status"), "sessionId": row.get("sessionId"), "tokens": used,
                             "why": row.get("holdReason") if row.get("status") == "held" else
                                    (row.get("waitingFor") or {}).get("asks") if str(row.get("status")).startswith("waiting") else
                                    " ".join(str(row.get("result") or row.get("error") or "").split())[:160]})
        shown.append({"id": pack["id"], "state": pack["state"], "startedAt": pack.get("startedAt"), "endedAt": pack.get("endedAt"),
                      "mainChatId": pack["mainChatId"], "waiting": pack.get("waiting"), "sessions": sessions,
                      "plans": plan_lines(root, {row.get("app") for row in rows}), "wakes": len(pack.get("wakes") or []),
                      "recap": (pack.get("recap") or {}).get("lead"), "pictures": _picture_data(root, pack)})
    return {"ok": True, "packs": shown, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
