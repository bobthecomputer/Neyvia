"""Durable backend-to-UI commands shared by the web service and model workers."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
import zlib
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .shown_text import shown_notice
from .state_recovery import WholeRecords, database_address, lost_of, not_json, repeats, use_wal, watched

log = logging.getLogger(__name__)

PANE_MAX_RECOVERIES = 3
PANE_MAX_RECOVERY_AGE_SECONDS = 10 * 60
# How long an event stays for a window that comes back. A signal only says "read again"; its content lives elsewhere.
SIGNAL_ACTIONS = ("agents.overview.changed", "indicator.updated", "sidebar.refreshed", "devices.changed",
                  "mission.timeline.changed", "attention.delivery", "tool.update", "workflow.state", "autopilot.state")
KEPT_ACTIONS = {"pane.show", "agents.message.sent"}  # read back later: an opened pane by its id, a delivery by its chat
SIGNAL_DAYS, EVENT_DAYS = 2, 60
# What a window that never followed this PC is sent first: the snapshot and the lists already hold the state.
FIRST_LOOK_BACK, FIRST_SECONDS = 1000, 120
SHRINK_FREE_BYTES = 32 * 1024 * 1024  # less empty space than this inside the file is simply filled up again
SHRINK_STEP_BYTES = 16 * 1024 * 1024
SHRINK_SECONDS = 4  # how long the one rewrite of an older file may hold up a writer; past this it is given up for now
KEPT_CONNECTIONS = 4  # open connections the running service holds between reads (UICommandBus.keep_open)

# Per-turn CL records (a task's completion snapshot and its protected interpreter
# state, up to 16 MiB each) are not window state. Kept in the shared `state` table
# they made GET /api/ui/state ~92 MB and every window load wait 15 s or more. They
# live in `turn_records`, compressed, read per chat and task on demand, and bounded:
# the newest few tasks per chat, superseded records age out, and a byte budget is
# the hard cap (oldest evicted first, never the record just written).
TURN_RECORD_KINDS = ("completion", "protected")
TURN_RECORDS_PER_CHAT = 6
TURN_RECORD_MAX_AGE_SECONDS = 30 * 24 * 3600
TURN_RECORD_BUDGET_BYTES = 128 * 1024 * 1024
# Keys the state table used before turn_records; ";" sorts right after ":" so each
# pair is an index range. Rows an older worker still writes are adopted on start.
_LEGACY_TURN_RANGES = tuple(("cl:" + kind + ":", "cl:" + kind + ";") for kind in TURN_RECORD_KINDS)


def _ends(action: str, at: float) -> str | None:
    """Events of this kind from before this time have no use any more; None for a kind that stays."""
    if action in KEPT_ACTIONS:
        return None
    days = SIGNAL_DAYS if action in SIGNAL_ACTIONS else EVENT_DAYS
    return datetime.fromtimestamp(at - days * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def prunable(path: Path, at: float) -> int:
    """How many events ``UICommandBus.prune`` would remove from this file; only reads it."""
    with closing(sqlite3.connect(database_address(path), uri=True, timeout=10)) as db:
        kinds = [(action, _ends(action, at)) for (action,) in db.execute("SELECT DISTINCT action FROM events").fetchall()]
        return sum(db.execute("SELECT count(*) FROM events WHERE action=? AND ts<? AND id!=(SELECT id FROM events WHERE action=? "
                              "ORDER BY ts DESC,id DESC LIMIT 1)", (action, before, action)).fetchone()[0]
                   for action, before in kinds if before)


def _pane_request_expired(ts):
    try:
        age = time.time() - datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        return not 0 <= age <= PANE_MAX_RECOVERY_AGE_SECONDS
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return True


_RESOLVED: dict[str, Path] = {}


def _resolved(path) -> Path:
    """Path.resolve(), asked of the disk once per existing absolute folder: every bus, setting and limit read starts
    here, and a state folder does not move while its service runs."""
    key = str(path)
    known = _RESOLVED.get(key)
    if known is None:
        known = Path(path).resolve()
        if os.path.isabs(key) and known.is_dir():
            if len(_RESOLVED) >= 512:
                _RESOLVED.clear()
            _RESOLVED[key] = known
    return known


def state_root(root: Path) -> Path:
    override = os.environ.get("NEYVIA_UI_STATE_ROOT")
    here = _resolved(root)
    if not override:
        return here
    named = _resolved(override)
    # A proof's disposable root, or any temporary folder, keeps its own bus. Inside the running service, and in the
    # shell of every chat it starts, the override names the person's live state: a proof run there once rearranged
    # Paul's real interface, and an agent's test in a temporary folder put five notices named "1" to "5" in his bell.
    if named != here and _disposable(here) and not _disposable(named):
        return here
    return named


def _disposable(root: Path) -> bool:
    if _resolved(root).is_relative_to(_resolved(tempfile.gettempdir())):
        return True
    try:
        from .proof_credential_guard import disposable
    except ImportError:
        return False
    return disposable(root)


# What only a version with the background helpers leaves in a state folder. The public v0.2.2 had none of these helpers and
# never writes these files, so a person who comes from it gets the careful choices of a new installation.
HELPER_TRACES = {
    "approvals": (".neyvia/waiting/state.json",),  # Neyvia answered waiting cards and questions; every look writes this file
    "recaps": (".neyvia/story-summaries/fill-budget.json", ".neyvia/story-summaries/fill-status.json"),  # recaps by themselves
    "sharing": (".neyvia/story-summaries", ".neyvia/waiting/state.json"),  # recaps and answers went to another company's model
    "tools": (".agent_control/mcp_broker.json", ".agent_control/mcp_servers.json"),  # own tool servers, whose tools ran without a question
}

# Where the mission watchdog's notices may go because of a name in the environment that other programs use too, such as
# NTFY_TOPIC. Installations that already got them there keep them; its receipts show that.
NOTICE_CHANNELS = ("ntfy", "telegram")


def _got_notices(folder: Path, channel: str) -> bool:
    """Whether the mission watchdog delivered a notice through this channel, as its receipts in this state folder say."""
    try:
        lines = (folder / ".agent_control" / "delivery_receipts.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (isinstance(row, dict) and row.get("channel") == channel and row.get("status") == "delivered"
                and str(row.get("event_kind")).startswith("watchdog.") and not str(row.get("delivery_url")).startswith("dry_run:")):
            return True
    return False


def _installation(db) -> dict[str, bool]:
    """``earlier``: Neyvia already ran with this state folder before the careful defaults. Each name in HELPER_TRACES: it
    also ran with that helper. Each of NOTICE_CHANNELS: its notices already came that way. What is written down counts,
    else what the folder shows now.

    ``events`` is the evidence for the first: every version has made that table on its first start."""
    known = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('installation','events')")}
    saved = {row[0]: json.loads(row[1]) is True for row in db.execute("SELECT key,value FROM installation")} if "installation" in known else {}
    earlier = saved.get("earlier", False) if "installation" in known else "events" in known
    missing = HELPER_TRACES.keys() - saved.keys()
    silent = [channel for channel in NOTICE_CHANNELS if channel not in saved]
    here = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent.parent if missing or silent else None
    folder = here if earlier else None
    return {"earlier": earlier, **saved, **{name: folder is not None and any((folder / trace).exists() for trace in HELPER_TRACES[name])
                                            for name in missing}, **{channel: _got_notices(here, channel) for channel in silent}}


def _remember_installation(db) -> None:
    """Write down once what already ran with this state folder. A choice that became the careful one for new
    installations asks this, so an installation that worked another way before keeps working that way."""
    names = {"earlier", *HELPER_TRACES, *NOTICE_CHANNELS}

    def written():
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='installation'").fetchone():
            return set()
        return {row[0] for row in db.execute("SELECT key FROM installation")}
    if names <= written():
        return
    db.commit()
    db.execute("BEGIN IMMEDIATE")  # two processes starting together agree on one answer
    if not names <= written():
        facts = _installation(db)
        db.execute("CREATE TABLE IF NOT EXISTS installation (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.executemany("INSERT OR IGNORE INTO installation VALUES(?, ?)", [(name, json.dumps(facts[name])) for name in sorted(names)])
    db.commit()


def earlier_installation_in(db, what: str = "earlier") -> bool:
    """Whether this settings store belongs to an installation from before the careful defaults; with ``what`` from
    HELPER_TRACES, one that really ran with that helper; from NOTICE_CHANNELS, one whose notices already came that way."""
    return _installation(db)[what]


def earlier_installation(root: Path, what: str = "earlier") -> bool:
    """The same answer for a state folder, read without creating anything. No store yet, or one that cannot be read,
    counts as new: the careful choice."""
    path = state_root(root) / ".agent_control" / "ui_commands.sqlite3"
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
            return earlier_installation_in(db, what)
    except (sqlite3.Error, ValueError):
        return False


def from_before_helpers(root: Path) -> bool:
    """Whether this installation comes from the public v0.2.2: Neyvia ran here before the careful defaults, and never with
    its background helpers. What has become wider since then (websites, apps on the agent desktop, Night Shift's own picks)
    stays closed there until the person chooses it. It stays closed too where nobody can tell: a store that cannot be read,
    or one that lost what was written down (_careful_settings). No store yet is a new installation."""
    path = state_root(root) / ".agent_control" / "ui_commands.sqlite3"
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
            facts = _installation(db)
    except (sqlite3.Error, ValueError):
        return True
    return facts.get("lost", False) or facts["earlier"] and not facts["approvals"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@repeats()
class UICommandBus:
    def __init__(self, root: Path):
        self.root = state_root(root)
        self.path = self.root / ".agent_control" / "ui_commands.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        self.changed = threading.Condition()
        self.receivers_enabled = False
        self._receivers = set()
        self.window_opened = None  # called when a window starts to listen
        self._connections = threading.local()
        self._idle = None  # connections ready for the next caller; None: every use opens and closes its own
        self._idle_lock = threading.Lock()
        self._changes = None
        self._nothing_after = None  # (data version, event id): as of that version no event follows that id
        with self.connect() as db:
            use_wal(db)
            _remember_installation(db)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
                    action TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_pane_show ON events(id) WHERE action='pane.show';
                DROP INDEX IF EXISTS events_overview_refresh;
                CREATE INDEX IF NOT EXISTS events_action_ts ON events(action, ts);
                CREATE TABLE IF NOT EXISTS acks (
                    event_id INTEGER NOT NULL, client TEXT NOT NULL, ok INTEGER NOT NULL,
                    error TEXT, ts TEXT NOT NULL, PRIMARY KEY(event_id, client));
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS turn_records (
                    kind TEXT NOT NULL, conversation TEXT NOT NULL, task TEXT NOT NULL,
                    digest TEXT NOT NULL, bytes INTEGER NOT NULL, updated REAL NOT NULL,
                    value BLOB NOT NULL, PRIMARY KEY(kind, conversation, task));
            """)
            from .follow_ups import TABLE, bring_over
            db.execute(TABLE)
            from .owner_trust import adopt_records
            adopt_records(db, self.root, new)
        self._adopt_legacy_turn_records()
        self._drop_check_folders()
        bring_over(self)

    @contextmanager
    def receiver(self, alive):
        """An owned stream's live socket, checked at dispatch rather than on a timer."""
        with self.changed:
            self._receivers.add(alive)
        try:
            if self.window_opened:
                self.window_opened()
            yield
        finally:
            with self.changed:
                self._receivers.discard(alive)

    def has_window(self) -> bool:
        with self.changed:
            receivers = tuple(self._receivers)
        return any(alive() for alive in receivers)

    def require_renderer(self, *, probe=False, principal=""):
        with self.changed:
            receivers = tuple(self._receivers)
        if self.receivers_enabled and not any(alive() for alive in receivers):
            raise ValueError("Open Neyvia first; no page is connected to the command bus. Nothing was queued.")
        shell = self.get('renderer:shell', {})
        age = time.time() - shell.get('observedAt', 0)
        if not probe and not (0 <= age <= 2.5 and shell.get('dom', {}).get('mounted') is True):
            raise ValueError("Open Neyvia first; a fresh mounted shell is required. Nothing was queued.")
        if probe:
            started = time.time()
            event = self.emit('renderer.probe', {'runtimeId': shell.get('runtimeId'),
                                                 'clientId': shell.get('clientId')})
            deadline = time.monotonic() + 1.5
            retried = False
            with self.changed:
                while True:
                    with self.connect() as db:
                        row = db.execute('SELECT ok FROM acks WHERE event_id=? AND client=?',
                                         (int(event['id']), principal + ':' + str(shell.get('clientId')))).fetchone()
                    if row is not None and row['ok'] == 1:
                        break
                    # A report received after this request is an independent
                    # witness from the actual mounted page, not cached liveness.
                    current = self.get('renderer:shell', {})
                    if (current.get('observedAt', 0) > started
                            and current.get('readinessProbe') == str(event['id'])
                            and current.get('dom', {}).get('mounted') is True
                            and any(alive() for alive in receivers)):
                        return current
                    remaining = deadline - time.monotonic()
                    if not retried and remaining < 1:
                        shell = current or shell
                        event = self.emit('renderer.probe', {'runtimeId': shell.get('runtimeId'),
                                                             'clientId': shell.get('clientId')})
                        retried = True
                    if remaining <= 0:
                        raise ValueError("Open Neyvia first; the mounted page did not answer its readiness probe. Nothing was queued.")
                    self.changed.wait(min(.05, remaining))
        return shell

    def keep_open(self):
        """The running service keeps a few connections open between uses. Opening one per read was most of an idle
        service's file traffic, and closing the last one also checkpointed and deleted the WAL each time. Only the
        service does this: Windows cannot delete a held file, so scratch and proof roots keep one connection per use.
        """
        from .database_changes import DatabaseChanges
        with self._idle_lock:
            if self._idle is None:
                self._idle, self._changes = [], DatabaseChanges(self.path)

    def close_kept(self):
        with self._idle_lock:
            idle, self._idle = self._idle or [], None
            changes, self._changes = self._changes, None
        for db in idle:
            db.close()
        if changes is not None:
            changes.close()

    def _take(self):
        with self._idle_lock:
            db = self._idle.pop() if self._idle else None
        if db is None:
            # One caller holds a connection at a time, but the next one may be on another thread. Also for one opened
            # before keep_open(): it can be given back after it.
            db = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        db.row_factory = sqlite3.Row
        return db

    def _give_back(self, db, *, reusable):
        if reusable and not db.in_transaction:
            with self._idle_lock:
                if self._idle is not None and len(self._idle) < KEPT_CONNECTIONS:
                    self._idle.append(db)
                    return
        db.close()

    @watched(lambda self: self.path)
    @contextmanager
    def connect(self):
        scope = getattr(self._connections, 'scope', None)
        shared = scope is not None and not scope['in_use']
        if shared:
            db, scope['in_use'] = scope['db'], True
        else:
            db = self._take()
        clean = False
        try:
            yield db
            db.commit()
            clean = True
        except Exception:
            db.rollback()
            raise
        finally:
            if shared:
                scope['in_use'] = False
            else:
                self._give_back(db, reusable=clean)

    @contextmanager
    def connection_scope(self):
        """Reuse an idle connection during one request, never its read results.

        Each connect operation still commits or rolls back independently. A
        nested operation gets its own connection, preserving existing nesting.
        The request releases its connection even when dispatch or checks fail.
        """
        if getattr(self._connections, 'scope', None) is not None:
            yield
            return
        db = self._take()
        self._connections.scope = {'db': db, 'in_use': False}
        clean = False
        try:
            yield
            clean = True
        finally:
            self._connections.scope = None
            self._give_back(db, reusable=clean)

    def emit(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if action == "notify" and isinstance(payload.get("message"), str):
            payload = {**payload, "message": shown_notice(payload["message"])}
        ts = now()
        with self.connect() as db:
            cursor = db.execute("INSERT INTO events(ts,action,payload) VALUES(?,?,?)",
                                (ts, action, json.dumps(payload)))
            identity = str(cursor.lastrowid)
            if cursor.lastrowid % 64 == 0:
                self._prune(db, SIGNAL_ACTIONS)
        with self.changed:
            self.changed.notify_all()
        return {"id": identity, "ts": ts, "action": action, "payload": payload}

    @staticmethod
    def _prune(db, actions, at: float | None = None) -> int:
        """Remove up to 256 events whose time is up, with their acknowledgements. The newest of each kind always
        stays, so a window that comes back still learns that something changed."""
        ids: list[tuple[int]] = []
        for action in actions:
            before = _ends(action, time.time() if at is None else at)
            if before is None or len(ids) >= 256:
                continue
            ids += [tuple(row) for row in db.execute(
                "SELECT id FROM events WHERE action=? AND ts<? AND id!=(SELECT id FROM events WHERE action=? "
                "ORDER BY ts DESC,id DESC LIMIT 1) ORDER BY ts LIMIT ?", (action, before, action, 256 - len(ids)))]
        db.executemany("DELETE FROM acks WHERE event_id=?", ids)
        db.executemany("DELETE FROM events WHERE id=?", ids)
        return len(ids)

    def prune(self, at: float | None = None) -> int:
        """One batch of the clean-up sweep, over every kind of event; how many went."""
        with self.connect() as db:
            actions = [row[0] for row in db.execute("""WITH RECURSIVE kinds(name) AS (SELECT min(action) FROM events
                UNION ALL SELECT (SELECT min(action) FROM events WHERE action>name) FROM kinds WHERE name IS NOT NULL)
                SELECT name FROM kinds WHERE name IS NOT NULL""")]
            return self._prune(db, actions, at)

    def shrink(self) -> bool:
        """Give empty space inside the file back to the disk, one short step a call; whether another step is worth it.
        SQLite itself only fills that space up again. A file from before this is rewritten once, which takes as long as
        what is really in it; from then on the end of the file can be cut off in small steps."""
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        try:
            page, free, pages = (db.execute("PRAGMA " + name).fetchone()[0] for name in ("page_size", "freelist_count", "page_count"))
            if free * page < SHRINK_FREE_BYTES or free < pages // 4:
                return False
            if db.execute("PRAGMA auto_vacuum").fetchone()[0] == 2:
                db.execute(f"PRAGMA incremental_vacuum({SHRINK_STEP_BYTES // page})").fetchall()
                more = db.execute("PRAGMA freelist_count").fetchone()[0] < free
            else:
                import shutil
                if shutil.disk_usage(self.path.parent).free < 4 * (pages - free) * page:
                    return False
                until = time.monotonic() + SHRINK_SECONDS
                db.set_progress_handler(lambda: time.monotonic() > until, 100)
                db.execute("PRAGMA auto_vacuum=INCREMENTAL")
                db.execute("VACUUM")
                db.set_progress_handler(None, 0)
                more = False
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        except sqlite3.OperationalError:
            return False  # busy, or longer than a writer should wait: the next clean-up tries again
        finally:
            db.close()
        return more

    def since(self, cursor: int = 0) -> list[dict[str, Any]]:
        # Every open window asks once a second. With nothing written since the last empty answer, the answer stands.
        version = self._changes.version() if self._changes is not None else None
        known = self._nothing_after
        if version is not None and known is not None and known[0] == version and cursor >= known[1]:
            return []
        with self.connect() as db:
            rows = db.execute("SELECT * FROM events WHERE id>? ORDER BY id LIMIT 200", (cursor,)).fetchall()
        if not rows and version is not None:
            self._nothing_after = (version, cursor)  # read before the rows: a commit in between is seen next time
        return [{"id": str(row["id"]), "ts": row["ts"], "action": row["action"],
                 "payload": json.loads(row["payload"])} for row in rows]

    def near_the_newest(self) -> int:
        """The cursor for a window that has none: the last FIRST_LOOK_BACK events follow it, and more when more happened in
        the moments in which such a window reads its snapshot and its lists."""
        since = datetime.fromtimestamp(time.time() - FIRST_SECONDS, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        with self.connect() as db:
            # Counted, not reckoned from the numbers: those can have gone on from a higher one (number_after).
            nearest, furthest = ((db.execute("SELECT id FROM events ORDER BY id DESC LIMIT 1 OFFSET ?", (count,)).fetchone() or (0,))[0]
                                 for count in (FIRST_LOOK_BACK, 10 * FIRST_LOOK_BACK))  # the second also when a clock was wrong
            before = db.execute("SELECT id FROM events WHERE id>? AND ts<? ORDER BY id DESC LIMIT 1", (furthest, since)).fetchone()
        return min(nearest, before[0] if before else furthest)

    def number_after(self, cursor: int) -> None:
        """A reader that follows from an event this store never had: an older store came back, or a new one took the place
        of a damaged one, and its numbers began again. The next event gets a number above every one handed out before (the
        time in ms, as the live chats count), so windows, other computers and programs go on from where they are."""
        if not 0 < cursor < 2 ** 52:  # a browser counts exactly up to 2 ** 53
            return
        with self.connect() as db:
            given = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
            if cursor <= (given[0] if given else 0):
                return
            above = max(cursor, min(int(time.time() * 1000), 2 ** 52))
            if given:
                db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='events' AND seq<?", (above, above))
            else:
                db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('events',?)", (above,))

    def ack(self, payload: dict, client: str):
        if not isinstance(payload.get("ok"), bool):
            raise ValueError("ok must be a boolean")
        identity = int(payload["id"])
        with self.connect() as db:
            row = db.execute("SELECT * FROM events WHERE id=?", (identity,)).fetchone()
            if not row:
                raise ValueError("Unknown event id")
            from .cl.renderer_effects import admit_ack
            event = {"id": str(identity), "action": row["action"], "payload": json.loads(row["payload"])}
            observation = admit_ack(event, payload, client)
            saved = db.execute("INSERT OR REPLACE INTO acks SELECT id,?,?,?,? FROM events WHERE id=?",
                               (client, payload["ok"], str(payload.get("error") or "")[:1000], now(), identity))
            if not saved.rowcount:
                raise ValueError("Unknown event id")
            if observation is not None:
                previous = db.execute("SELECT value FROM state WHERE key=?",
                                      ("renderer:pane:" + str(identity),)).fetchone()
                previous = json.loads(previous[0]) if previous else {}
                # Keep the fact that this request was actually shown, even
                # after an unmount/failure report overwrites its live state.
                observation["presented"] = bool(previous.get("presented", previous.get("acknowledged")) or
                    observation.get("acknowledged") and observation.get("mounted") and observation.get("visible"))
                db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",
                           ("renderer:pane:" + str(identity), json.dumps(observation)))
        with self.changed:
            self.changed.notify_all()
        return {"id": str(identity), "ok": payload["ok"],
                **({"observation": observation} if observation is not None else {})}

    def pane_recovery_message(self, event):
        if _pane_request_expired(event["ts"]):
            return "This pane request expired. Ask to open it again."
        recovery = self.get("renderer:pane-recovery:" + str(event["id"]), {})
        if len(recovery.get("attachments", [])) >= PANE_MAX_RECOVERIES:
            return f"Automatic opening stopped after {PANE_MAX_RECOVERIES} attempts. Ask to open this pane again."
        return None

    def pending_pane(self, attachment_id=None):
        """Only the current, never-presented request may open on attachment.

        History is not a queue of windows to reopen. In particular, a pane the
        owner already saw and closed must stay closed across reconnects. A
        read-only lookup does not spend attempts. A renderer claims one attempt
        per document attachment, atomically, so concurrent windows share the
        bound and repeated polling/reconnects on that page do not spend more.
        """
        if attachment_id is not None and (not isinstance(attachment_id, str) or not attachment_id.strip()
                                          or len(attachment_id) > 128):
            raise ValueError("A renderer attachment id is required")
        with self.connect() as db:
            if attachment_id is not None:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM events WHERE action='pane.show' ORDER BY id DESC LIMIT 1").fetchone()
            if row is None:
                return None
            payload = json.loads(row["payload"])
            current = db.execute("SELECT value FROM state WHERE key='pane'").fetchone()
            if (not payload.get("observationRequired") or not current or
                    json.loads(current[0]).get("paneId") != payload.get("paneId")):
                return None
            report = db.execute("SELECT value FROM state WHERE key=?", ("renderer:pane:" + str(row["id"]),)).fetchone()
            report = json.loads(report[0]) if report else {}
            # Reports from older builds did not retain presented separately.
            if report.get("presented", report.get("acknowledged")):
                return None
            if _pane_request_expired(row["ts"]):
                return None
            key = "renderer:pane-recovery:" + str(row["id"])
            recovery = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
            attachments = json.loads(recovery[0])["attachments"] if recovery else []
            if len(attachments) >= PANE_MAX_RECOVERIES and attachment_id not in attachments:
                return None
            if attachment_id is not None and attachment_id not in attachments:
                db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",
                           (key, json.dumps({"attachments": [*attachments, attachment_id]})))
            return {"id": str(row["id"]), "ts": row["ts"], "action": row["action"], "payload": payload}

    def get(self, key: str, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key: str, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(value)))

    def update(self, key: str, patch: dict) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
            value = {**(json.loads(row[0]) if row else {}), **patch}
            db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(value)))
        return value

    def update_row(self, key: str, name: str, patch: dict, defaults: dict | None = None) -> dict:
        """Change some fields of one entry of a saved map and answer the entry. Read and written in one transaction, so
        two writers of the same entry never lose each other's fields. ``defaults`` fill only what the entry lacks."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
            value = (json.loads(row[0]) if row else None) or {}
            value[name] = {**(defaults or {}), **(value.get(name) or {}), **patch}
            db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(value)))
        return value[name]

    def snapshot(self, *, window_only=False):
        """Read the fields the window consumes, or the complete UI state."""
        if window_only:
            keys = ("sessions", "projects", "image:requested", "cleanupPolicy", "transparency")
            with self.connect() as db:
                rows = db.execute("SELECT key,value FROM state WHERE key IN (?,?,?,?,?)", keys).fetchall()
                latest = db.execute("SELECT MAX(id) FROM events").fetchone()[0]
            # latestEvent: where a window that has never followed the stream may start (nxBus.js openLive).
            return {**{row["key"]: json.loads(row["value"]) for row in rows}, "latestEvent": int(latest or 0)}

        legacy = " ".join("AND NOT (key>=? AND key<?)" for _ in _LEGACY_TURN_RANGES)
        with self.connect() as db:
            rows = db.execute("SELECT key,value FROM state WHERE key NOT LIKE 'approval:%' " + legacy,
                              [bound for pair in _LEGACY_TURN_RANGES for bound in pair]).fetchall()
        return {row["key"]: json.loads(row["value"]) for row in rows}

    @staticmethod
    def _turn_identity(kind, conversation, task):
        if kind not in TURN_RECORD_KINDS:
            raise ValueError("Unknown turn record kind")
        conversation = conversation or "unscoped"
        if not isinstance(conversation, str) or not isinstance(task, str) or not task:
            raise ValueError("A turn record needs its chat and task")
        return kind, conversation, task

    def put_turn_record(self, kind: str, conversation: str, task: str, value) -> None:
        kind, conversation, task = self._turn_identity(kind, conversation, task)
        raw = json.dumps(value).encode()
        digest = hashlib.sha256(raw).hexdigest()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            same = db.execute("SELECT 1 FROM turn_records WHERE kind=? AND conversation=? AND task=? AND digest=?",
                              (kind, conversation, task, digest)).fetchone()
            if same:
                # Unchanged state: record the activity, skip recompressing and rewriting megabytes.
                db.execute("UPDATE turn_records SET updated=? WHERE kind=? AND conversation=? AND task=?",
                           (time.time(), kind, conversation, task))
                return
            packed = zlib.compress(raw, 1)
            db.execute("INSERT OR REPLACE INTO turn_records VALUES(?,?,?,?,?,?,?)",
                       (kind, conversation, task, digest, len(packed), time.time(), packed))
            self._prune_turn_records(db, keep=(kind, conversation, task))

    def get_turn_record(self, kind: str, conversation: str, task: str, default=None):
        kind, conversation, task = self._turn_identity(kind, conversation, task)
        with self.connect() as db:
            row = db.execute("SELECT value FROM turn_records WHERE kind=? AND conversation=? AND task=?",
                             (kind, conversation, task)).fetchone()
            if row is None:
                # Written by a worker still on the old build since this service started.
                legacy = db.execute("SELECT value FROM state WHERE key=?", (
                    "cl:" + kind + ":" + json.dumps([conversation, task], separators=(",", ":")),)).fetchone()
                return json.loads(legacy[0]) if legacy else default
        try:
            return json.loads(zlib.decompress(row[0]))
        except (zlib.error, ValueError):  # packed, so no check of the file can see that it is broken
            log.warning("The %s record of one turn cannot be read", kind)
            return default

    def turn_records(self, conversation: str) -> list[dict[str, Any]]:
        """One chat's per-turn records, newest first, without their values."""
        with self.connect() as db:
            rows = db.execute("SELECT kind,task,bytes,updated FROM turn_records WHERE conversation=? "
                              "ORDER BY updated DESC", (conversation or "unscoped",)).fetchall()
        return [{"kind": row["kind"], "task": row["task"], "storedBytes": row["bytes"],
                 "updatedAt": row["updated"]} for row in rows]

    @staticmethod
    def _prune_turn_records(db, keep=None):
        ranked = ("SELECT rowid FROM (SELECT rowid, ROW_NUMBER() OVER (PARTITION BY kind, conversation "
                  "ORDER BY updated DESC) AS n FROM turn_records) WHERE n > ?")
        db.execute("DELETE FROM turn_records WHERE rowid IN (" + ranked + ")", (TURN_RECORDS_PER_CHAT,))
        # A chat's newest record survives age (an owner may resume a paused task late); the budget does not.
        db.execute("DELETE FROM turn_records WHERE updated < ? AND rowid IN (" + ranked + ")",
                   (time.time() - TURN_RECORD_MAX_AGE_SECONDS, 1))
        total = db.execute("SELECT COALESCE(SUM(bytes), 0) FROM turn_records").fetchone()[0]
        if total <= TURN_RECORD_BUDGET_BYTES:
            return
        for row in db.execute("SELECT rowid,kind,conversation,task,bytes FROM turn_records ORDER BY updated").fetchall():
            if total <= TURN_RECORD_BUDGET_BYTES:
                break
            if (row[1], row[2], row[3]) != keep:
                db.execute("DELETE FROM turn_records WHERE rowid=?", (row[0],))
                total -= row[4]

    def _drop_check_folders(self):
        """The folders of Neyvia's own tests were once saved as projects. They are nobody's, so they leave the list. One
        that somebody asked for by name, or made a screen control choice for, stays: that choice is still followed."""
        if not (projects := self.get("projects")):
            return
        from .connected_sessions.claude_items import is_own_check_folder
        gone = {path for path, row in projects.items()
                if is_own_check_folder(self.root, path) and not ((row or {}).get("added") or (row or {}).get("screenControl"))}
        if not gone:
            return
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM state WHERE key='projects'").fetchone()
            kept = {path: value for path, value in json.loads(row[0]).items() if path not in gone}
            db.execute("INSERT OR REPLACE INTO state VALUES('projects',?)", (json.dumps(kept),))

    def _adopt_legacy_turn_records(self):
        """Move per-turn CL rows out of the window state once; cheap index probe otherwise."""
        bounds = [bound for pair in _LEGACY_TURN_RANGES for bound in pair]
        probe = " OR ".join("(key>=? AND key<?)" for _ in _LEGACY_TURN_RANGES)
        with self.connect() as db:
            if db.execute("SELECT 1 FROM state WHERE " + probe + " LIMIT 1", bounds).fetchone() is None:
                return
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT rowid,key,value FROM state WHERE " + probe + " ORDER BY rowid", bounds).fetchall()
            if not rows:
                return
            # INSERT OR REPLACE gives each write a fresh rowid, so rowid order is write order.
            newest, started = rows[-1][0], time.time()
            for rowid, key, value in rows:
                kind = key[3:key.index(":", 3)]
                try:
                    conversation, task = json.loads(key[len(kind) + 4:])
                    self._turn_identity(kind, conversation, task)
                except (ValueError, TypeError):
                    continue
                raw = value.encode()
                packed = zlib.compress(raw, 1)
                db.execute("INSERT OR IGNORE INTO turn_records VALUES(?,?,?,?,?,?,?)",
                           (kind, conversation, task, hashlib.sha256(raw).hexdigest(), len(packed),
                            started - (newest - rowid) / 1000, packed))
            db.execute("DELETE FROM state WHERE " + probe, bounds)
            self._prune_turn_records(db)


_buses: dict[str, UICommandBus] = {}
_lock = threading.Lock()


def _careful_settings(path: Path, ending: str = "new") -> Path:
    """A new store in place of a damaged one. Nobody can tell any more what the person had chosen, so everything that
    allows something starts with the strictest choice until they decide again in Settings: Local only, no tool updates or
    notices by themselves, Danger mode off and no standing permission. The files an older version kept of those last two
    count as known, so they give nothing back."""
    from .owner_trust import _OLD_FILES, _old_file
    partial = path.with_name(f"{path.name}.{ending}")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(partial)) as db, db:
        db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO state VALUES('settings',?)", (json.dumps({"localOnly": True, "toolAutoUpdate": "ask"}),))
        db.execute("CREATE TABLE installation (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.executemany("INSERT INTO installation VALUES(?,'false')", [(name,) for name in ("earlier", *HELPER_TRACES, *NOTICE_CHANNELS)])
        db.execute("INSERT INTO installation VALUES('lost','true')")  # what a new installation may do by itself is closed here too
        db.execute("CREATE TABLE owner_records (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        for name in _OLD_FILES:
            db.executemany("INSERT INTO owner_records VALUES(?,?)", [(name, "{}"), (name + ":file", _old_file(path.parents[1], name)[1])])
        db.execute("INSERT INTO owner_records VALUES('project-programs',?)", (json.dumps({"since": time.time(), "earlier": False}),))
    return partial


def _read_choices(bus: UICommandBus) -> None:
    with bus.connect() as db:
        db.execute("SELECT max(length(value)) FROM state").fetchone()


_CHOICES = ("state", "installation", "owner_records")
SETTINGS_LOST = ("Your settings could not be read, so they are back to the defaults, with Local only on, Danger mode off and nothing allowed "
                 "without asking. Check them in Settings.")
SETTINGS_KEPT = "The file with your settings was damaged. All your settings could still be read and are kept."


SETTINGS_PARTLY = ("The file with your settings was damaged. Your settings are kept, but what agents may do without asking is back to the "
                   "strictest choice: Danger mode is off and nothing is allowed without asking. Check it in Settings.")


def _not_records(db) -> str:
    """The owner's records that cannot be read. Beside them, under ``:file``, is the text of an older version's file."""
    return not_json(db, "owner_records", "value") + " AND name NOT LIKE '%:file'"


class _Choices(WholeRecords):
    def places(self, db):
        there = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner_records'").fetchone()
        return super().places(db) + ([_not_records(db)] if there else [])


def _lost_choices(path: Path) -> tuple[str, ...]:
    """The tables that go back to the strictest choice. A table counts as lost when one row may be missing: it may be the
    one that said no. Without the settings themselves nothing else is trusted either."""
    lost = set(lost_of(path, _CHOICES))
    try:
        with closing(sqlite3.connect(path, timeout=15)) as db:
            db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
            for table in ("state", "installation"):
                if table not in lost and db.execute(f"SELECT count(*) FROM {not_json(db, table, 'value')} OR typeof(key)<>'text'").fetchone()[0]:
                    lost.add(table)
            if "owner_records" not in lost and db.execute(f"SELECT count(*) FROM {_not_records(db)}").fetchone()[0]:
                lost.add("owner_records")
    except (sqlite3.DatabaseError, UnicodeDecodeError):
        return _CHOICES
    return _CHOICES if "state" in lost else _CHOICES[1:] if lost else ()


def _keep_choices(path: Path, fresh: Path) -> str:
    """Choices are kept whole or not at all: with a part of them, Neyvia could allow more than the person had chosen.
    The rest of the file, what its windows were told, is kept as far as it can be read. Answers what to say."""
    lost = _lost_choices(path)
    if not lost:
        return SETTINGS_KEPT
    aside = _careful_settings(path, "careful")
    try:
        with closing(sqlite3.connect(fresh, isolation_level=None)) as db:
            db.execute("ATTACH DATABASE ? AS careful", (str(aside),))
            for table in lost:
                sql = db.execute("SELECT sql FROM careful.sqlite_master WHERE name=?", (table,)).fetchone()[0]
                db.execute(f"DROP TABLE IF EXISTS main.{table}")
                db.execute(sql)
                db.execute(f"INSERT INTO main.{table} SELECT * FROM careful.{table}")
    finally:
        aside.unlink(missing_ok=True)
    return SETTINGS_LOST if "state" in lost else SETTINGS_PARTLY


def bus_for(root: Path) -> UICommandBus:
    key = str(state_root(root))
    with _lock:
        if key not in _buses:
            from .state_recovery import open_or_replace
            said = [SETTINGS_LOST]
            _buses[key] = open_or_replace(
                Path(key) / ".agent_control" / "ui_commands.sqlite3", lambda: UICommandBus(Path(key)),
                lambda _: said[0], check=_read_choices, fresh=_careful_settings,
                fill=_Choices(lambda path, fresh: said.__setitem__(0, _keep_choices(path, fresh)), state="value", installation="value",
                              events="payload", follow_ups_over="value"), after=lambda: UICommandBus(Path(key)))
        return _buses[key]
