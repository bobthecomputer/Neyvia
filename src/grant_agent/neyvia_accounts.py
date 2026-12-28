"""Neyvia accounts: who can sign in to this PC's Neyvia, and where they are signed in.

The first account in ``.agent_control/neyvia_web_admin.json`` is the PC owner. Everyone can
change their own name and password and end their own sessions; only the owner adds people,
resets their passwords, removes them or signs them out. The owner, sitting at this PC, can choose
a new password without the old one (``owner_is_here``); that is the way back from a forgotten or
never seen password, and nobody on another device or another account of this PC has it. When the
account comes from the environment (``SYNTELOS_ACCOUNT_PASSWORD``) the list is read-only here.

Two commands go through ``POST /api/backend`` (and the desktop bridge, which signs in as the
owner): ``accounts_list_command`` and ``accounts_update_command`` with an ``op``. With the
owner's sign-in only one of Neyvia's own pages changes anything (``local_caller``): a program on
this PC signs in as the owner without a password too, and would otherwise make itself an account
that stays. Passwords are stored only as PBKDF2 records; nothing here writes one in clear text.
"""
from __future__ import annotations

from pathlib import Path
import ipaddress
import json
import logging
import re
import threading
import time
from typing import Any

log = logging.getLogger("neyvia.accounts")

ACCOUNT_COMMANDS = frozenset({"accounts_list_command", "accounts_update_command"})

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
DISPLAY_NAME_MAX = 60
PASSWORD_MIN = 8
PASSWORD_MAX = 256
# The desktop bridge signs in for one call and signs out again; its sessions are not devices.
_BRIDGE_AGENT = "python-urllib"

_write_lock = threading.Lock()


class AccountError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def public(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message, "message": self.message}


# -- devices -----------------------------------------------------------------------------


def _describe_device(user_agent: str) -> str:
    """A short name for a browser, like "Chrome on Windows" or "Safari on iPhone"."""
    agent = str(user_agent or "")
    if not agent:
        return "Unknown device"
    lower = agent.lower()
    if lower.startswith(_BRIDGE_AGENT):
        return "Neyvia desktop app"
    if "iphone" in lower:
        system = "iPhone"
    elif "ipad" in lower:
        system = "iPad"
    elif "android" in lower:
        system = "Android"
    elif "windows" in lower:
        system = "Windows"
    elif "mac os" in lower or "macintosh" in lower:
        system = "Mac"
    elif "linux" in lower or "x11" in lower:
        system = "Linux"
    else:
        system = ""
    if "edg/" in lower or "edga/" in lower or "edgios/" in lower:
        browser = "Edge"
    elif "firefox/" in lower or "fxios/" in lower:
        browser = "Firefox"
    elif "opr/" in lower:
        browser = "Opera"
    elif "chrome/" in lower or "crios/" in lower:
        browser = "Chrome"
    elif "safari/" in lower:
        browser = "Safari"
    else:
        browser = "Browser"
    return f"{browser} on {system}" if system else browser


def describe_device(user_agent: str) -> str:
    result = _describe_device(user_agent)
    from .proofs_d_neyvia import account_device
    account_device(user_agent, result)
    return result


def request_device(handler: Any) -> tuple[str, str]:
    """The user agent and client address of a request, through a local proxy such as Tailscale serve."""
    headers = getattr(handler, "headers", None)
    agent = str(headers.get("User-Agent") or "") if headers is not None else ""
    address = str((getattr(handler, "client_address", None) or ("",))[0] or "")
    if headers is not None and address in {"127.0.0.1", "::1"}:
        # As in password_caller: what stands before the last address is the sender's own text.
        named = headers.get_all("X-Forwarded-For") if hasattr(headers, "get_all") else [headers.get("X-Forwarded-For")]
        forwarded = ",".join(filter(None, named or [])).split(",")[-1].strip()
        if forwarded:
            address = forwarded
    return agent, address


# -- checking a password -------------------------------------------------------------------


class PasswordTries:
    """Makes guessing slow: after a few wrong passwords in a row, the next try has to wait, up to a minute.

    Counted per account and per device that asks, so a stranger's guesses never keep the owner out on their own device.
    A try counts before its password is checked: many at once are not many free ones."""

    FREE, LONGEST, FORGET, MOST = 5, 60.0, 30 * 60, 4096

    def __init__(self, clock: Any = time.monotonic) -> None:
        self._clock, self._lock = clock, threading.Lock()
        self._rows: dict[tuple[str, str], tuple[int, float, float]] = {}  # tries, not before, last try

    def wait(self, key: tuple[str, str]) -> float:
        """Seconds this try has to wait; 0 lets it through and counts it."""
        with self._lock:
            now = self._clock()
            tries, until, last = self._rows.get(key, (0, 0.0, now))
            if now - last > self.FORGET:
                tries, until = 0, 0.0
            if now < until:
                return until - now
            tries += 1
            if tries == self.FREE:
                log.warning("%s wrong passwords in a row from one device; its next tries have to wait", tries)
            delay = min(self.LONGEST, 2.0 ** min(tries - self.FREE, 10)) if tries >= self.FREE else 0.0
            self._rows.pop(key, None)
            self._rows[key] = (tries, now + delay, now)  # newest last
            while len(self._rows) > self.MOST:
                del self._rows[next(iter(self._rows))]
            return 0.0

    def right(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._rows.pop(key, None)


_CHECKS = threading.BoundedSemaphore(4)  # one check takes a tenth of a second of a core, by design


def password_caller(handler: Any) -> str:
    """The device a password comes from, as far as it cannot choose its own name ("" for a call inside this program)."""
    if handler is None or getattr(handler, "connection", None) is None:
        return ""
    from .local_caller import OTHER, peer_account

    address = str((getattr(handler, "client_address", None) or ("",))[0] or "")
    try:
        if ipaddress.ip_address(address.split("%", 1)[0]).is_loopback:
            account = peer_account(handler)
            # A proxy adds the address it saw at the end of the list, or as a last header of its own; what stands before
            # that is the sender's own text.
            seen = ",".join(handler.headers.get_all("X-Forwarded-For") or [""]).split(",")[-1].strip()
            if not seen or account == OTHER:
                return "this PC, " + account
            address = seen
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return address[:64]
    if ip.version == 6 and ip.is_global:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))  # one device can use any address of its /64 network
    return str(getattr(ip, "ipv4_mapped", None) or ip)


def right_password(backend: Any, username: object, password: str, record: Any, caller: str = "") -> bool:
    """Check one password. Raises ``AccountError`` when this device has to wait first."""
    from .web_backend import _verify_password

    if not isinstance(record, dict):
        return False
    tries = backend.__dict__.setdefault("_password_tries", PasswordTries())
    key = (_key(username), caller)
    seconds = tries.wait(key) if caller else 0.0
    if seconds:
        seconds = int(seconds) + 1
        raise AccountError("too_many_tries", "The password was wrong too many times. "
                           f"Wait {seconds} second{'' if seconds == 1 else 's'}, then try again.", 429)
    with _CHECKS:
        right = _verify_password(password, record)
    if right and caller:
        tries.right(key)
    return right


# -- the account file ----------------------------------------------------------------------


def _key(username: object) -> str:
    return str(username or "").strip().casefold()


def environment_managed() -> bool:
    import os

    return bool(os.environ.get("SYNTELOS_ACCOUNT_PASSWORD") or os.environ.get("GRAND_AGENT_ADMIN_PASSWORD"))


def _clean_display_name(value: object, fallback: str) -> str:
    name = " ".join(str(value or "").split())
    if len(name) > DISPLAY_NAME_MAX:
        raise AccountError("invalid_name", f"A name can be at most {DISPLAY_NAME_MAX} characters.")
    return name or fallback


def _check_password(password: object) -> str:
    value = str(password or "")
    if len(value) < PASSWORD_MIN:
        raise AccountError("weak_password", f"Use at least {PASSWORD_MIN} characters.")
    if len(value) > PASSWORD_MAX:
        raise AccountError("invalid_password", f"A password can be at most {PASSWORD_MAX} characters.")
    if any(char in value for char in "\r\n\x00"):
        raise AccountError("invalid_password", "A password can't contain line breaks.")
    return value


def _save(backend: Any, users: list[dict[str, Any]]) -> None:
    from .web_backend import ADMIN_CONFIG_RELATIVE_PATH, _normalise_admin_payload, _write_private_json

    payload = dict(backend.admin_config)
    payload["users"] = users
    payload = _normalise_admin_payload(payload)
    _write_private_json(backend.root / ADMIN_CONFIG_RELATIVE_PATH, payload)
    backend.admin_config = payload


def _find(users: list[dict[str, Any]], username: object) -> dict[str, Any] | None:
    wanted = _key(username)
    return next((user for user in users if _key(user.get("username")) == wanted), None)


def session_identity(backend: Any, username: str) -> str | None:
    """What a session of ``username`` is bound to: the account's name, role and credential."""
    import hashlib
    import os

    user = _find(backend.admin_users, username)
    if user is None:
        return None
    if environment_managed():
        # Environment accounts get a fresh salt at every start; bind to the secret itself.
        secret = os.environ.get("SYNTELOS_ACCOUNT_PASSWORD") or os.environ.get("GRAND_AGENT_ADMIN_PASSWORD") or ""
        credential: object = hashlib.sha256(secret.encode("utf-8")).hexdigest()
    else:
        credential = user.get("password")
    return json.dumps(
        {"username": _key(user.get("username")), "role": str(user.get("role") or ""), "credential": credential},
        sort_keys=True,
        default=str,
    )


# -- commands ------------------------------------------------------------------------------


def _public_user(user: dict[str, Any], *, owner: str, me: str, sessions: list[dict[str, Any]]) -> dict[str, Any]:
    username = str(user.get("username") or "")
    mine = [row for row in sessions if _key(row.get("username")) == _key(username)]
    return {
        "username": username,
        "displayName": str(user.get("displayName") or username),
        "role": "owner" if _key(username) == owner else "member",
        "createdAt": str(user.get("createdAt") or ""),
        "isYou": _key(username) == me,
        "devices": len(mine),
        "lastSeenAt": mine[0]["lastSeenAt"] if mine else None,
    }


def _devices(sessions: list[dict[str, Any]], current: str) -> list[dict[str, Any]]:
    return [
        {**{key: value for key, value in row.items() if key not in {"node", "via"}},
         "device": describe_device(str(row.get("userAgent") or "")), "current": row.get("id") == current}
        for row in sessions
        if not str(row.get("userAgent") or "").lower().startswith(_BRIDGE_AGENT)
    ]


def list_accounts(backend: Any, session: dict[str, Any]) -> dict[str, Any]:
    users = backend.admin_users
    owner = _key(backend.username)
    me = _key(session.get("username"))
    current = str(session.get("sessionId") or "")
    sessions = _devices(backend.web_auth_sessions.sessions(), current)
    you = _find(users, me)
    if you is None:
        raise AccountError("unknown_account", "This account no longer exists. Sign in again.", 401)
    result: dict[str, Any] = {
        "you": {
            **_public_user(you, owner=owner, me=me, sessions=sessions),
            "sessions": [row for row in sessions if _key(row.get("username")) == me],
        },
        "isOwner": me == owner,
        "managed": "environment" if environment_managed() else "local",
        "passwordMin": PASSWORD_MIN,
    }
    if me == owner:
        result["people"] = [_public_user(user, owner=owner, me=me, sessions=sessions) for user in users]
    return result


def _end_sessions(backend: Any, username: str) -> None:
    """Sign an account out everywhere, with the picture and clip addresses it was given."""
    from .connected_media_tickets import revoke_account

    backend.web_auth_sessions.revoke_where(username=username)
    revoke_account(backend.root, username)


def _sign_out(backend: Any, rows: list[dict[str, Any]], *, handler: Any, everything: bool = False, owner: bool = False) -> int:
    """End these sign-ins, with all their devices still had. What the devices had is written down first, so that a page that
    is open there can't sign in again without the password in between."""
    from .signed_out_devices import end_with

    try:
        end_with(backend, rows, handler=handler, everything=everything, owner=owner)
    finally:
        ended = backend.web_auth_sessions.revoke_ids([str(row["id"]) for row in rows])
    return ended


def owner_is_here(handler: Any, backend: Any) -> bool:
    """The request comes from a program that the PC owner's own account on this computer runs, on this computer."""
    from .local_caller import OWNER, forwarded, peer_account

    return (getattr(handler, "connection", None) is not None and not forwarded(handler.headers)
            and backend.can_create_local_session(handler) and peer_account(handler) == OWNER)


def update_account(backend: Any, session: dict[str, Any], payload: dict[str, Any], device: tuple[str, str] = ("", ""),
                   *, here: bool = False, caller: str = "", handler: Any = None) -> dict[str, Any]:
    """Run one change. Returns the new account list, plus ``_token`` when this device needs a new session.

    ``here`` (owner_is_here) and ``caller`` (password_caller) are what the service saw, never what the request says;
    ``handler`` is the request itself, None for a call inside this program."""
    from .web_backend import _hash_record, _utc_now

    op = str(payload.get("op") or "")
    owner = _key(backend.username)
    me = _key(session.get("username"))
    is_owner = me == owner
    current = str(session.get("sessionId") or "")
    sessions = backend.web_auth_sessions
    target_name = str(payload.get("username") or "").strip() or me
    target_key = _key(target_name)

    def require_owner() -> None:
        if not is_owner:
            raise AccountError("owner_required", "Only the PC owner can manage other people's accounts.", 403)

    if op in {"signOut", "signOutOthers", "signOutAll"}:
        from .signed_out_devices import named, same_device

        if op == "signOut":
            session_id = str(payload.get("sessionId") or "")
            if not session_id:
                raise AccountError("invalid_request", "Say which device to sign out.")
            if session_id == current:
                raise AccountError("current_session", "Use Sign out to leave this device.")
            rows = named(backend.root, sessions.sessions() if is_owner else sessions.sessions(me))
            chosen = next((row for row in rows if row["id"] == session_id), None)
            # Another browser of the same phone or PC goes with it, except the one that asks.
            mine = next((row for row in rows if row["id"] == current), {})
            gone = [] if chosen is None else [chosen] if same_device(chosen, mine) else [row for row in rows if same_device(row, chosen) or row is chosen]
            ended = _sign_out(backend, gone, handler=handler, owner=is_owner)
        elif op == "signOutOthers" or is_owner and target_key == me:
            ended = _sign_out(backend, [row for row in sessions.sessions(me) if row["id"] != current],
                              handler=handler, everything=is_owner, owner=is_owner)
            sessions.revoke_where(username=me, keep=current or None)
        else:
            require_owner()
            ended = _sign_out(backend, sessions.sessions(target_name), handler=handler, owner=True)
            _end_sessions(backend, target_name)
        return {**list_accounts(backend, session), "ended": ended}

    if environment_managed():
        raise AccountError("environment_managed",
                           "This PC's account is set by its environment. Change it there, then restart Neyvia.", 409)

    token: str | None = None
    with _write_lock:
        users = [dict(user) for user in backend.admin_users]
        if op == "create":
            require_owner()
            username = str(payload.get("username") or "").strip()
            if not USERNAME_PATTERN.match(username):
                raise AccountError("invalid_username",
                                   "Use 1 to 32 letters, digits, dots, dashes or underscores, starting with a letter or digit.")
            if _find(users, username) is not None:
                raise AccountError("username_taken", f"There is already an account called {username}.", 409)
            users.append({
                "username": username,
                "displayName": _clean_display_name(payload.get("displayName"), username),
                "role": "account",
                "password": _hash_record(_check_password(payload.get("password"))),
                "source": "account_screen",
                "createdAt": _utc_now(),
            })
            _save(backend, users)
        elif op == "profile":
            user = _find(users, target_name)
            if user is None:
                raise AccountError("unknown_account", f"There is no account called {target_name}.", 404)
            if target_key != me:
                require_owner()
            user["displayName"] = _clean_display_name(payload.get("displayName"), str(user.get("username") or ""))
            _save(backend, users)
        elif op == "password":
            user = _find(users, me)
            if user is None:
                raise AccountError("unknown_account", "This account no longer exists. Sign in again.", 401)
            given = str(payload.get("currentPassword") or "")
            # The owner may never have seen a password: the first one is made by Neyvia, and this PC signs in without it.
            if not (is_owner and here and not given) and not right_password(backend, me, given, user.get("password"), caller):
                raise AccountError("wrong_password", "Your current password isn't right.", 403)
            user["password"] = _hash_record(_check_password(payload.get("newPassword")))
            # The new password ends every session of this account; this device keeps going.
            _sign_out(backend, [row for row in sessions.sessions(me) if row["id"] != current],
                      handler=handler, everything=is_owner, owner=is_owner)
            _save(backend, users)
            _end_sessions(backend, str(user.get("username") or me))
            if is_owner:  # the note Neyvia wrote with its own first password now holds one that no longer works
                from .web_backend import ADMIN_PASSWORD_RELATIVE_PATH
                (Path(backend.root) / ADMIN_PASSWORD_RELATIVE_PATH).unlink(missing_ok=True)
            if current:
                from .signed_out_devices import caller as device_of
                from .web_push_sign_ins import move_messages

                token = backend._create_session_for_user(user, str(user.get("username") or ""), device=device,
                                                         caller=device_of(backend.root, handler))
                move_messages(backend.root, current, str((backend.web_auth_sessions.lookup(token) or {}).get("sessionId") or ""))
        elif op == "reset":
            require_owner()
            if target_key == me:
                raise AccountError("use_password", "Change your own password with your current one.")
            user = _find(users, target_name)
            if user is None:
                raise AccountError("unknown_account", f"There is no account called {target_name}.", 404)
            user["password"] = _hash_record(_check_password(payload.get("newPassword")))
            _sign_out(backend, sessions.sessions(target_name), handler=handler, owner=True)
            _save(backend, users)
            _end_sessions(backend, str(user.get("username") or target_name))
        elif op == "remove":
            require_owner()
            if target_key == owner:
                raise AccountError("owner_account", "The PC owner's account can't be removed.")
            user = _find(users, target_name)
            if user is None:
                raise AccountError("unknown_account", f"There is no account called {target_name}.", 404)
            _sign_out(backend, sessions.sessions(target_name), handler=handler, owner=True)
            _save(backend, [user for user in users if _key(user.get("username")) != target_key])
            _end_sessions(backend, str(user.get("username") or target_name))
        else:
            raise AccountError("unknown_op", f"Unknown account change: {op or '(none)'}")

    if token:
        refreshed = backend.web_auth_sessions.lookup(token) or session
        result = list_accounts(backend, refreshed)
        result["_token"] = token
        return result
    return list_accounts(backend, session)


def handle_account_command(backend: Any, session: dict[str, Any], command: str, payload: Any,
                           device: tuple[str, str] = ("", ""), *, here: bool = False, caller: str = "",
                           handler: Any = None) -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    if command == "accounts_list_command":
        result = list_accounts(backend, session)
    elif command == "accounts_update_command":
        result = update_account(backend, session, body, device, here=here, caller=caller, handler=handler)
    else:
        raise AccountError("unknown_command", f"Unknown accounts command: {command}", 404)
    # On this PC the owner chooses a new password without the current one, so the form need not ask for it.
    result["you"]["canSetPassword"] = here and result["isOwner"] and not environment_managed()
    return result


def respond_account_command(handler: Any, backend: Any, command: str, payload: Any) -> None:
    """Answer ``POST /api/backend`` for an accounts command; a new session cookie rides along when needed."""
    from .web_backend import _apply_security_headers, _json_response, _send_cors_headers, _write_response_body

    session = backend.authenticated_session(handler) or {}
    try:
        result = handle_account_command(backend, session, command, payload, request_device(handler),
                                        here=owner_is_here(handler, backend), caller=password_caller(handler), handler=handler)
    except AccountError as exc:
        _json_response(handler, exc.status, exc.public())
        return
    except Exception:  # noqa: BLE001 - never leak a traceback to a client
        _json_response(handler, 500, {"ok": False, "code": "accounts_failed", "error": "The account change failed."})
        return
    token = result.pop("_token", None)
    if not token:
        _json_response(handler, 200, {"ok": True, "data": result})
        return
    body = json.dumps({"ok": True, "data": result}, separators=(",", ":")).encode("utf-8")
    handler.send_response(200)
    backend._set_session_cookie(handler, token)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    _apply_security_headers(handler)
    _send_cors_headers(handler)
    handler.end_headers()
    _write_response_body(handler, body)
