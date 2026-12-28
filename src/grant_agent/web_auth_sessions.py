"""Durable storage for web account sessions.

Only SHA-256 digests of bearer tokens are written to disk. Each session is bound
to a fingerprint of its account: changing an account's password or removing it ends
that account's sessions only. Without a per-account fingerprint (``user_identity``)
the store falls back to one fingerprint for every account, as it used to.

Rows also keep what the account screen shows about a device: a short user-agent
string, the address it signed in from, and when it was last used.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterator

from .durability import file_transaction
from .state_recovery import damaged, database_address, move_aside, report
from .storage_trouble import reason

# A session stays valid while it is used: each use (at most once a day) moves its
# expiry to 180 days from then, so a device someone keeps using never asks to sign
# in again. It ends on sign-out, after 180 days unused, or when the account
# identity changes (a new password, or the account is removed).
WEB_AUTH_SESSION_TTL_SECONDS = 180 * 24 * 60 * 60
WEB_AUTH_SESSION_RENEW_AFTER_SECONDS = 24 * 60 * 60
_ALLOWED_ROLES = {"account", "operator", "admin"}
# Last use is written at most this often, so a page polling every few seconds
# does not turn every request into a database write.
LAST_SEEN_RESOLUTION_SECONDS = 5 * 60
# A sign-in never used again after its first five minutes (a script's or a check's one-off sign-in: 5446 of 5628
# live rows on 2 Nov) ends after 7 days instead of 180. Any later use moves last_seen, so it lives on as above.
UNUSED_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
_SESSION_ID_LENGTH = 16


def session_id(token_hash: str) -> str:
    """A public handle for a session: a prefix of its token's digest, never the token."""
    return str(token_hash)[:_SESSION_ID_LENGTH]


class _FileUse:
    """Who in this program uses the file now. SQLite can take the whole program down when a file is swapped under an
    open connection, so the damaged one is only replaced while nobody does."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._users = 0

    @contextmanager
    def shared(self) -> Iterator[None]:
        with self._changed:
            self._users += 1
        try:
            yield
        finally:
            with self._changed:
                self._users -= 1
                self._changed.notify_all()

    @contextmanager
    def alone(self) -> Iterator[None]:
        with self._changed:  # held to the end: shared() waits for it
            self._changed.wait_for(lambda: self._users == 0)
            yield


_FILE_USE: dict[str, _FileUse] = {}
_FILE_USE_LOCK = threading.Lock()


def _with_a_working_file(action):
    """A damaged store is replaced once and the action repeated on the new one. These actions do not call each other."""
    @wraps(action)
    def run(self, *args, **kwargs):
        try:
            with self._file_use.shared():
                return action(self, *args, **kwargs)
        except sqlite3.DatabaseError as error:
            if not damaged(error):
                raise
        self._replace_damaged()
        with self._file_use.shared():
            return action(self, *args, **kwargs)
    return run


class WebAuthSessions:
    """Process-safe, persistent session store rooted in an application's data dir."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        auth_identity: str,
        user_identity: Callable[[str], str | None] | None = None,
        ttl_seconds: int = WEB_AUTH_SESSION_TTL_SECONDS,
        clock: Any = time.time,
    ) -> None:
        if not isinstance(auth_identity, str) or not auth_identity:
            raise ValueError("auth_identity must be a non-empty account fingerprint")
        if int(ttl_seconds) < 1:
            raise ValueError("ttl_seconds must be positive")
        self.directory = Path(root).resolve() / ".neyvia"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._restrict_permissions(self.directory, directory=True)
        self.path = self.directory / "web-auth-sessions.sqlite3"
        self._identity_hash = hashlib.sha256(auth_identity.encode("utf-8")).hexdigest()
        self._user_identity = user_identity
        self.ttl_seconds = int(ttl_seconds)
        self.ended = 0  # goes up when sign-ins were ended here, so nothing remembers one past that
        self._clock = clock
        with _FILE_USE_LOCK:
            self._file_use = _FILE_USE.setdefault(str(self.path.resolve()), _FileUse())
        self._start()

    @staticmethod
    def _restrict_permissions(path: Path, *, directory: bool = False) -> None:
        # POSIX permissions are enforced where available. On Windows, the
        # directory inherits the user's private application-data ACL.
        try:
            path.chmod(0o700 if directory else 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout = 15000")
            # journal_mode changes do not consistently honor busy_timeout.
            # Warm connections must not compete for a journal transition;
            # cold concurrent initializers retain the same 15-second bound.
            deadline = time.monotonic() + 15
            while True:
                try:
                    if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                        db.execute("PRAGMA journal_mode = WAL")
                    break
                except sqlite3.OperationalError as error:
                    code = getattr(error, 'sqlite_errorcode', 0) & 255
                    if code not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or time.monotonic() >= deadline:
                        raise
                    time.sleep(.05)
            db.execute("PRAGMA synchronous = FULL")
            self._restrict_permissions(self.path)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(self.path) + suffix)
                if sidecar.exists():
                    self._restrict_permissions(sidecar)
        except BaseException:
            db.close()
            raise
        return db

    @contextmanager
    def _as_it_is(self) -> Iterator[sqlite3.Connection]:
        """The list for reading only, where even opening it the usual way fails because SQLite cannot make its two
        companion files. Raises when it cannot be sure to see the newest list: an ended sign-in must stay ended."""
        log = Path(str(self.path) + "-wal")

        def seen() -> tuple[object, ...]:
            found = self.path.stat()
            return found.st_ino, found.st_size, found.st_mtime_ns, log.exists() and log.stat().st_size

        before = seen()
        if before[3]:
            # The newest changes are still in the log. Alone with the file, SQLite reads them without a companion.
            db = sqlite3.connect(database_address(self.path.resolve(), 'rw'), uri=True, timeout=5, isolation_level=None)
        else:
            db = sqlite3.connect(database_address(self.path.resolve(), 'ro&immutable=1'), uri=True, isolation_level=None)
        try:
            if before[3]:
                db.execute("PRAGMA locking_mode = EXCLUSIVE")
            else:
                db.execute("PRAGMA query_only = ON")
            yield db
            if not before[3] and seen() != before:  # it was opened as a file nobody changes
                raise sqlite3.OperationalError("the list of sign-ins changed while it was read")
        finally:
            db.close()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def _replace_damaged(self) -> None:
        """Start the store again when its file is broken. It holds only sign-ins, and one that cannot be read would keep
        everybody out for good; now they sign in once more. Whoever comes second finds the new file and keeps it."""
        with self._file_use.alone(), file_transaction(self.path.with_name(self.path.name + ".recovery")):
            try:
                self._initialise()
                with self._connection() as db:
                    if db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok":
                        return
            except sqlite3.DatabaseError as error:
                if not damaged(error):
                    raise
            kept = move_aside(self.path)
            self._initialise()
        report(self.directory.parent, self.path, kept,
               "The list of signed-in devices could not be read, so every device has to sign in again.")

    @_with_a_working_file
    def _start(self) -> None:
        self._initialise()

    def _initialise(self) -> None:
        with self._connection() as db:
            # Serialize the column snapshot and migration across processes.
            # Autocommit DDL otherwise lets several cold writers see missing
            # columns, then race to add the same column.
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """CREATE TABLE IF NOT EXISTS web_auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    identity_hash TEXT NOT NULL,
                    username TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS web_auth_sessions_expiry "
                "ON web_auth_sessions(expires_at)"
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(web_auth_sessions)")}
            for name, kind in (
                ("user_agent", "TEXT NOT NULL DEFAULT ''"),
                ("address", "TEXT NOT NULL DEFAULT ''"),
                ("last_seen", "REAL NOT NULL DEFAULT 0"),
                ("node", "TEXT NOT NULL DEFAULT ''"),  # Tailscale's id of the device it signed in from
                ("via", "TEXT NOT NULL DEFAULT ''"),  # and of the phone entry it came through
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE web_auth_sessions ADD COLUMN {name} {kind}")
        self._restrict_permissions(self.path)

    @staticmethod
    def _unused_expired(created_at: Any, last_seen: Any, now: float) -> bool:
        """A sign-in nobody used after its first five minutes, older than UNUSED_SESSION_TTL_SECONDS."""
        return float(last_seen or 0) <= float(created_at) and float(created_at) <= now - UNUSED_SESSION_TTL_SECONDS

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _timestamp(epoch: float) -> str:
        return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")

    def _identity_for(self, username: str) -> str | None:
        """The fingerprint a session of ``username`` must carry; None once the account is gone."""
        if self._user_identity is None:
            return self._identity_hash
        identity = self._user_identity(username)
        if not identity:
            return None
        return hashlib.sha256(f"user:{identity}".encode("utf-8")).hexdigest()

    def _valid_identity(self, stored: str, expected: str | None) -> bool:
        if expected is None:
            return False
        if hmac.compare_digest(str(stored), expected):
            return True
        # A session issued before fingerprints were per account carries the shared one.
        return self._user_identity is not None and hmac.compare_digest(str(stored), self._identity_hash)

    @_with_a_working_file
    def issue(
        self,
        user: dict[str, object],
        fallback_username: str = "",
        *,
        user_agent: str = "",
        address: str = "",
        node: str = "",
        via: str = "",
    ) -> str:
        username = str(user.get("username") or fallback_username).strip()
        role = str(user.get("role") or "account").strip().lower()
        if not username or role not in _ALLOWED_ROLES:
            raise ValueError("A valid account user and role are required")
        identity_hash = self._identity_for(username)
        if identity_hash is None:
            raise ValueError("This account no longer exists")
        now = float(self._clock())
        token = secrets.token_urlsafe(32)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM web_auth_sessions WHERE expires_at <= ? OR (last_seen <= created_at AND created_at <= ?)",
                       (now, now - UNUSED_SESSION_TTL_SECONDS))
            from .proofs_e_wz import check_session_issued, session_snapshot
            live_before = session_snapshot(db)
            db.execute(
                """INSERT INTO web_auth_sessions
                   (token_hash, identity_hash, username, display_name, role, created_at, expires_at,
                    user_agent, address, last_seen, node, via)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    self._token_hash(token),
                    identity_hash,
                    username,
                    str(user.get("displayName") or username),
                    role,
                    now,
                    now + self.ttl_seconds,
                    str(user_agent or "")[:300],
                    str(address or "")[:80],
                    now,
                    str(node or "")[:80],
                    str(via or "")[:80],
                ),
            )
            check_session_issued(db, self._token_hash(token),
                                 (identity_hash, username, str(user.get("displayName") or username), role,
                                  now, now + self.ttl_seconds, str(user_agent or "")[:300], str(address or "")[:80], now),
                                 live_before)
            db.commit()
        return token

    def lookup(self, token: str | None) -> dict[str, str] | None:
        """Who this sign-in belongs to, or None. When nothing can be saved (a full disk, a folder that may not be
        changed) the same checks run on the list as it is, and only the note of when it was last used is left out."""
        try:
            return self._lookup(token)
        except (sqlite3.OperationalError, OSError) as error:
            if not reason(error, self.directory.parent):
                raise
            try:
                with self._file_use.shared():
                    return self._lookup_unsaved(str(token))
            except (sqlite3.Error, OSError):
                raise error from None  # not sure, so nobody gets in

    def _lookup_unsaved(self, token: str) -> dict[str, str] | None:
        now = float(self._clock())
        token_hash = self._token_hash(token)
        with self._as_it_is() as db:
            row = db.execute(
                """SELECT identity_hash, username, display_name, role, created_at, expires_at, last_seen
                   FROM web_auth_sessions WHERE token_hash = ?""",
                (token_hash,),
            ).fetchone()
        if row is None or self._refused(row, self._identity_for(str(row[1])), now):
            return None
        return self._shown(row, token_hash)

    def _refused(self, row: tuple[Any, ...], expected: str | None, now: float) -> bool:
        identity_hash, _username, _display_name, role, created_at, expires_at, last_seen = row
        return (
            float(expires_at) <= now
            or self._unused_expired(created_at, last_seen, now)
            or not self._valid_identity(str(identity_hash), expected)
            or str(role) not in _ALLOWED_ROLES
        )

    def _shown(self, row: tuple[Any, ...], token_hash: str) -> dict[str, str]:
        _identity_hash, username, display_name, role, created_at, _expires_at, _last_seen = row
        return {
            "username": str(username),
            "displayName": str(display_name),
            "role": str(role),
            "createdAt": self._timestamp(float(created_at)),
            "sessionId": session_id(token_hash),
        }

    @_with_a_working_file
    def _lookup(self, token: str | None) -> dict[str, str] | None:
        if not isinstance(token, str) or not token:
            return None
        now = float(self._clock())
        token_hash = self._token_hash(token)
        # Ordinary UI polls/ACKs read a snapshot concurrently. A required
        # write reopens under the writer lock and rereads the principal; it
        # cannot renew a revoked or changed session using the earlier row.
        for writing in (False, True):
            with self._connection() as db:
                db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
                row = db.execute(
                    """SELECT identity_hash, username, display_name, role, created_at, expires_at, last_seen
                       FROM web_auth_sessions WHERE token_hash = ?""",
                    (token_hash,),
                ).fetchone()
                if row is None:
                    return None
                identity_hash, username, display_name, role, created_at, expires_at, last_seen = row
                expected = self._identity_for(str(username))
                invalid = self._refused(row, expected, now)
                upgrade = not hmac.compare_digest(str(identity_hash), str(expected))
                renew = float(expires_at) - now < self.ttl_seconds - WEB_AUTH_SESSION_RENEW_AFTER_SECONDS
                updated = upgrade or renew or now - float(last_seen or 0) >= LAST_SEEN_RESOLUTION_SECONDS
                if (invalid or updated) and not writing:
                    continue
                if invalid:
                    db.execute("DELETE FROM web_auth_sessions WHERE token_hash = ?", (token_hash,))
                    from .proofs_e_wz import check_session_rejected
                    check_session_rejected(db, token_hash)
                    return None
                if updated:
                    db.execute(
                        "UPDATE web_auth_sessions SET identity_hash = ?, expires_at = ?, last_seen = ? "
                        "WHERE token_hash = ?",
                        (expected, now + self.ttl_seconds if renew else float(expires_at), now, token_hash),
                    )
                from .proofs_e_wz import check_session_lookup
                check_session_lookup(db, token_hash, row, expected, now, self.ttl_seconds, renew,
                                     updated)
                result = self._shown(row, token_hash)
                from .proofs_d_neyvia import account_session
                account_session(db, token_hash, expected, str(username), result)
            return result

    @_with_a_working_file
    def sessions(self, username: str | None = None) -> list[dict[str, object]]:
        """Live sessions, most recently used first; only ``username``'s when given."""
        now = float(self._clock())
        query = (
            "SELECT token_hash, identity_hash, username, created_at, expires_at, user_agent, address, last_seen, node, via "
            "FROM web_auth_sessions WHERE expires_at > ? AND NOT (last_seen <= created_at AND created_at <= ?)"
        )
        args: tuple[object, ...] = (now, now - UNUSED_SESSION_TTL_SECONDS)
        if username is not None:
            query += " AND username = ? COLLATE NOCASE"
            args = (*args, username)
        with self._connection() as db:
            rows = db.execute(query + " ORDER BY last_seen DESC, created_at DESC", args).fetchall()
        found = []
        for token_hash, identity_hash, name, created_at, expires_at, user_agent, address, last_seen, node, via in rows:
            if not self._valid_identity(str(identity_hash), self._identity_for(str(name))):
                continue
            found.append({
                "id": session_id(token_hash),
                "username": str(name),
                "userAgent": str(user_agent or ""),
                "address": str(address or ""),
                "createdAt": self._timestamp(float(created_at)),
                "lastSeenAt": self._timestamp(float(last_seen or created_at)),
                "expiresAt": self._timestamp(float(expires_at)),
                "node": str(node or ""),
                "via": str(via or ""),
            })
        return found

    @_with_a_working_file
    def outdated_ids(self) -> set[str]:
        """The public ids of the saved sessions that count no more because their account or its password changed since. One
        that only ran out isn't among them."""
        with self._connection() as db:
            rows = db.execute("SELECT token_hash, identity_hash, username FROM web_auth_sessions").fetchall()
        return {session_id(row[0]) for row in rows if not self._valid_identity(str(row[1]), self._identity_for(str(row[2])))}

    @_with_a_working_file
    def revoke_where(
        self,
        *,
        username: str | None = None,
        session: str | None = None,
        keep: str | None = None,
    ) -> int:
        """End sessions by account and/or public id, except the one whose public id is ``keep``."""
        if username is None and session is None:
            raise ValueError("Say whose sessions to end")
        clauses: list[str] = []
        args: list[object] = []
        if username is not None:
            clauses.append("username = ? COLLATE NOCASE")
            args.append(username)
        if session is not None:
            if len(str(session)) != _SESSION_ID_LENGTH:
                return 0
            clauses.append("substr(token_hash, 1, ?) = ?")
            args.extend([_SESSION_ID_LENGTH, str(session)])
        if keep:
            clauses.append("substr(token_hash, 1, ?) != ?")
            args.extend([_SESSION_ID_LENGTH, str(keep)])
        with self._connection() as db:
            cursor = db.execute("DELETE FROM web_auth_sessions WHERE " + " AND ".join(clauses), tuple(args))
        self.ended += 1
        return int(cursor.rowcount or 0)

    @_with_a_working_file
    def revoke_ids(self, sessions: list[str]) -> int:
        """End the sessions with these public ids."""
        with self._connection() as db:
            count = sum(int(db.execute("DELETE FROM web_auth_sessions WHERE substr(token_hash, 1, ?) = ?",
                                       (_SESSION_ID_LENGTH, str(session))).rowcount or 0)
                        for session in sessions if len(str(session)) == _SESSION_ID_LENGTH)
        self.ended += 1
        return count

    @_with_a_working_file
    def revoke(self, token: str | None) -> None:
        if not isinstance(token, str) or not token:
            return
        with self._connection() as db:
            db.execute(
                "DELETE FROM web_auth_sessions WHERE token_hash = ?",
                (self._token_hash(token),),
            )
            from .proofs_e_wz import check_session_rejected
            check_session_rejected(db, self._token_hash(token))
        self.ended += 1
