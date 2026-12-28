"""Who is really at the other end of a request to this PC's service.

Every account on a computer shares 127.0.0.1, and so does anything that forwards to it (Tailscale Serve, an SSH
tunnel, a reverse proxy). The address, the Host header and a missing Origin therefore never prove "the owner, on this
PC". The three questions here are answered from what the caller cannot choose: the headers a proxy always adds, the
headers a page cannot set, and the operating system's own record of which account holds the client's end of the socket.
"""
from __future__ import annotations

import ipaddress
import os
import sys
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

DESKTOP_SHELL_ORIGINS = frozenset({"http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"})

# About the request now being served: one of Neyvia's own pages sent it (True), or a program did (False). None outside a
# request: a step of Neyvia's own.
ASKED_BY_PERSON: ContextVar[bool | None] = ContextVar("neyvia_asked_by_person", default=None)


@contextmanager
def asked_by_person(person: bool):
    """What runs inside is asked by the person's own window (True) or by a program (False)."""
    token = ASKED_BY_PERSON.set(person)
    try:
        yield
    finally:
        ASKED_BY_PERSON.reset(token)


OWNER = "owner"      # the account this service runs as
SYSTEM = "system"    # the computer itself: root, SYSTEM or a service account, such as Tailscale
OTHER = "other"      # another person's account on this computer
UNKNOWN = "unknown"  # nobody could be found at the other end

# Pages of another origin that carry their own capability in the address and never use the owner's session.
_OWN_CAPABILITY = ("/api/ui/mobile-preview/", "/api/application/", "/api/app-factory/")
# Addresses that any page may open: they carry their own capability, or tell and change nothing.
_OPEN_READS = (*_OWN_CAPABILITY, "/api/ui/artifact/", "/api/openrouter/oauth/callback/", "/api/peer/v1/", "/api/sdk/", "/api/auth/status",
               "/api/health", "/api/browser-click-probe")


def carries_a_key(path: str) -> bool:
    """Whether an address lets its holder in by its own key instead of a sign-in: a preview, an app, a download."""
    return path.startswith((*_OWN_CAPABILITY, "/api/ui/artifact/", "/api/ui/scroll/download/"))


def forwarded(headers) -> bool:
    """A proxy passed this request on, so it did not start on this PC, whatever Host it names.

    Tailscale Serve always adds X-Forwarded-*; a client behind it can add headers but never remove these."""
    return any(str(name).lower().startswith(("x-forwarded-", "tailscale-")) or str(name).lower() in {"forwarded", "x-real-ip", "via"}
               for name in headers.keys())


def foreign_page(headers, public_url: str | None = None) -> bool:
    """A web page that is not Neyvia's own sent this request.

    Browsers attach the owner's cookie to a request from any page on this PC, also one on another port (the port is
    not part of a cookie's site), and a plain form or text/plain post needs no permission first. They also say where
    it came from, in two headers no page can change. Programs send neither."""
    site = str(headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site == "same-origin":
        return False
    origin = str(headers.get("Origin") or "").strip()
    if not origin:
        return site in {"same-site", "cross-site"}
    if origin in DESKTOP_SHELL_ORIGINS or origin in {os.environ.get("NEYVIA_BROWSER_UI_ORIGIN"), os.environ.get("NEYVIA_GAMEDEV_UI_ORIGIN"),
                                                     os.environ.get("NEYVIA_REMOTE_UI_ORIGIN")}:
        return False
    try:
        page = urlsplit(origin)
        public = urlsplit(str(public_url or "")).netloc.lower()
    except ValueError:
        return True
    own = {str(headers.get(name) or "").strip().lower() for name in ("Host", "X-Forwarded-Host")} | {public}
    return page.scheme not in {"http", "https"} or not page.netloc or page.netloc.lower() not in own


def from_browser(headers) -> bool:
    """Whether a browser page sent this, whichever page it was. Another PC's Neyvia, an agent and a script send neither."""
    return bool(headers.get("Origin") or headers.get("Sec-Fetch-Site"))


# Whatever these carry, they answer a card, change a setting or an account, or widen what may run unasked.
_THE_PERSONS = frozenset({
    "connected_session_answer_command", "answer_agent_question_command", "answer_connected_app_chat_command",
    "approve_neyvia_dynamic_plan_command", "review_contextual_correction_command", "review_quality_challenge_command",
    "review_agent_brief_command", "settings_update_command", "set_approval_mode_command", "trust_mcp_server_command",
    "trust_module_publisher_command", "review_module_permissions_command", "set_host_session_control_command",
    "decide_capability_evolution_trial_command", "act_connected_app_window_command",
    "accounts_update_command",
})
# In a command's arguments these say that the person said yes.
_SAID_YES = ("approved", "approvedPermissions", "approved_permissions", "reviewConfirmed", "authorizedSecurity")
# These are Neyvia's own notes to itself about what a turn may do.
_RIGHTS = frozenset({"_permissionMode", "_allowMutation", "_nativeMutationTools"})
# These only with the argument that decides something; without it they read.
_DECIDING = {"neyvia_danger_mode_command": "enabled", "neyvia_agent_starts_command": "choice", "connected_second_look_settings_command": "enabled",
             "connected_judge_settings_command": "patch", "connected_session_options_command": "choice"}


def _claims_rights(value) -> bool:
    """Whether arguments carry one of ``_RIGHTS`` anywhere, such as in a step or a job of a list."""
    if isinstance(value, dict):
        return any(key in _RIGHTS and row or _claims_rights(row) for key, row in value.items())
    return isinstance(value, list) and any(map(_claims_rights, value))


def decides_for_person(command: str, arguments) -> bool:
    """Whether a command gives the person's own answer: to a chat's question, or for what Neyvia may do unasked. A program
    that has their sign-in, such as an agent's script, may read these but never decides them."""
    arguments = arguments if isinstance(arguments, dict) else {}
    if command in _THE_PERSONS or any(arguments.get(name) for name in _SAID_YES) or _claims_rights(arguments):
        return True
    if command in _DECIDING:
        return _DECIDING[command] in arguments
    if command == "neyvia_launch_command":  # Start on the start card is the person's own click
        return str(arguments.get("op") or "view") != "view"
    if command == "neyvia_after_task_command":  # how far agents go after a task, and what stays of each plan
        return str(arguments.get("action") or "get") != "get"
    if command == "neyvia_trusted_folders_command":  # which folders never ask for trust
        return str(arguments.get("action") or "list") != "list"
    if command == "standing_permissions_command":
        return str(arguments.get("action") or "list") not in {"list", "scope_list"}
    if command == "connected_live_command":  # their own hands on a page, an app or a build
        return str(arguments.get("action") or "status") in {"live_on", "input"}
    if command == "rsi_loop_command":  # what Neyvia changes in itself
        op = str(arguments.get("op") or "status")
        return op in {"build", "promote", "keep", "publish", "rollback", "hold", "decline", "discard"} or op == "policy" and arguments.get("patch") is not None
    if command == "neyvia_update_live_command":  # which version runs; switching it is theirs
        return str(arguments.get("op") or "") != "status"
    if command == "connected_harness_loop_command":
        return arguments.get("op") in {"configure", "promote", "rollback"}
    if command == "apply_control_room_mission_action_command":
        return str(arguments.get("action") or "").strip().lower() in {"approve-latest", "reject-latest"}
    if command == "start_harness_job_command":  # a finished plan with its own rights; conductor_plan_command makes a new one
        return bool(arguments.get("conductor"))
    if command in {"start_control_room_mission_command", "quickstart_control_room_mission_command", "save_workspace_profile_command"}:
        named = arguments.get("userProfile") or arguments.get("user_profile") or arguments.get("profile")
        return str(named or "").strip().lower() in {"experimental", "hands_free_builder"}  # these change files without a question
    if command == "send_agent_chat_command":  # a turn with more rights than reading
        return arguments.get("permissionMode", "read-only") != "read-only" or arguments.get("workspaceToolsAllowed") is True
    return False


def decides_at(path: str, body) -> bool:
    """The same for the addresses that take such a decision without a command."""
    body = body if isinstance(body, dict) else {}
    if path == "/api/ui/waiting":
        return bool(body.get("settings"))
    if path == "/api/ui/runtime":
        return body.get("action") in {"policy", "profile"}
    if path == "/api/ui/parallel":
        return bool(body.get("approved"))
    return path in {"/api/ui/approve", "/api/ui/decline", "/api/ui/settings", "/api/ui/attention/settings", "/api/ui/team"}


def refuses_page(path: str, headers, public_url: str | None = None) -> bool:
    """Whether a request that changes something must stop here: it came from a page that is not Neyvia's own."""
    return not path.startswith(_OWN_CAPABILITY) and foreign_page(headers, public_url)


def refuses_page_read(path: str, headers, public_url: str | None = None) -> bool:
    """The same for a GET that carries the owner's session: some start a program, write a file or mark something as seen."""
    return path.startswith("/api/") and not path.startswith(_OPEN_READS) and foreign_page(headers, public_url)


def open_local(request, *, timeout: float):
    """urlopen for a program on this PC. A company's or VPN's proxy cannot reach this PC's 127.0.0.1, and must never see
    the session, the chat's credential, a recording or a page's content that such a call carries."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout)


def open_url(request, *, timeout: float):
    """urlopen for an address that may be on this PC or elsewhere: a program here is asked directly, never through a proxy."""
    url = request if isinstance(request, str) else request.full_url
    return (open_local if on_this_pc(url) else urllib.request.urlopen)(request, timeout=timeout)


def no_proxy_for(*hosts: str) -> dict[str, str]:
    """NO_PROXY for a program started from here, and only beside a proxy variable: on its own it makes Python, and so
    the web tools, forget the proxy of the system settings."""
    if not any(os.environ.get(name) or os.environ.get(name.upper()) for name in ("http_proxy", "https_proxy", "all_proxy")):
        return {}
    listed = ",".join(filter(None, (os.environ.get("NO_PROXY") or os.environ.get("no_proxy"), *hosts)))
    return {"NO_PROXY": listed, "no_proxy": listed}


def on_this_pc(url: str) -> bool:
    host = str(urlsplit(url).hostname or "").lower().rstrip(".")
    try:
        address = None if host == "localhost" else ipaddress.ip_address(host)
        # 0.0.0.0 is what a model server that listens everywhere calls itself; a program that asks it reaches this PC.
        return address is None or address.is_loopback or address.is_unspecified
    except ValueError:
        return False


def peer_account(handler) -> str:
    """Whose program holds the other end of this request's connection: OWNER, SYSTEM, OTHER or UNKNOWN."""
    connection = getattr(handler, "connection", None)
    if connection is None:
        return OWNER  # an in-process call; every request from the network has its connection
    known = getattr(handler, "_neyvia_peer_account", None)
    if known is None:
        try:
            known = _account(int(handler.client_address[1]), int(connection.getsockname()[1]))
        except Exception:  # whatever kept the system from answering, nobody was found: the password page, never an error
            known = UNKNOWN
        handler._neyvia_peer_account = known  # one handler serves one connection
    return known


def listener_account(port: int) -> str:
    """Whose program waits for connections on a port of this PC: OWNER, SYSTEM, OTHER or UNKNOWN.

    Asked before something private is sent to a program that was not started here: whoever takes a free port first gets
    what is meant for it. A waiting socket is a connection whose far port is 0."""
    try:
        return _windows_account(port, 0) if os.name == "nt" else _posix_kind(_posix_uids(port, 0))
    except Exception:  # the system did not say
        return UNKNOWN


def _account(client: int, service: int) -> str:
    if os.name == "nt":
        return _windows_account(client, service)
    try:
        uids = _posix_uids(client, service)
    except (OSError, ValueError):
        uids = set()
    if not uids:
        return OWNER if _held_by_us(client, service) else UNKNOWN
    return _posix_kind(uids)


def _posix_uids(client: int, service: int) -> set[int]:
    return _mac_uids(client, service) if sys.platform == "darwin" else _linux_uids(client, service)


def _posix_kind(uids: set[int]) -> str:
    kinds = {_posix_account(uid) for uid in uids}
    return next((kind for kind in (OTHER, SYSTEM, OWNER) if kind in kinds), UNKNOWN)


def _posix_account(uid: int) -> str:
    if uid == os.getuid():
        return OWNER
    import pwd
    try:
        shell = pwd.getpwuid(uid).pw_shell
    except KeyError:
        shell = ""
    return SYSTEM if uid < 500 or shell.endswith(("nologin", "false")) else OTHER


def _mac_uids(client: int, service: int) -> set[int]:
    """The kernel's own table of TCP connections, the one netstat reads: every account's, in some 30 ms.

    Each connection is a run of 8-byte aligned records that start with their length and kind: the first (0x10) names
    the ports, the next (0x01) the account. A sandboxed service is shown only its own; then `_held_by_us` answers."""
    import ctypes
    import struct
    read, name, size = ctypes.CDLL(None, use_errno=True).sysctlbyname, b"net.inet.tcp.pcblist_n", ctypes.c_size_t(0)
    read.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
    if read(name, None, ctypes.byref(size), None, 0):
        raise OSError(ctypes.get_errno(), "The connection table is not available")
    size.value += 262144  # connections opened since
    table = ctypes.create_string_buffer(size.value)
    if read(name, table, ctypes.byref(size), None, 0):
        raise OSError(ctypes.get_errno(), "The connection table is not available")
    raw, uids, ours = table.raw[:size.value], set(), False
    at = struct.unpack_from("=I", raw)[0] if len(raw) >= 4 else len(raw)
    while at + 8 <= len(raw):
        length, kind = struct.unpack_from("=II", raw, at)
        if length < 8 or at + length > len(raw):
            break
        if kind == 0x10 and length >= 20:
            ours = struct.unpack_from("!HH", raw, at + 16) == (service, client)  # its far port, then its own
        elif kind == 0x01 and ours and length >= 68:
            uids.add(struct.unpack_from("=I", raw, at + 64)[0])
        at += (length + 7) & ~7
    return uids


def _linux_uids(client: int, service: int) -> set[int]:
    uids = set()
    for name in ("tcp", "tcp6"):
        try:
            with open(f"/proc/net/{name}", encoding="ascii") as table:
                rows = [line.split() for line in table][1:]
        except OSError:
            continue
        for row in rows:
            ports = tuple(int(address.rsplit(":", 1)[1], 16) for address in row[1:3])
            if ports == (client, service) and row[3] != "06":  # a finished connection keeps no owner
                uids.add(int(row[7]))
    return uids


def _held_by_us(client: int, service: int) -> bool:
    import psutil
    for process in psutil.process_iter():
        try:
            if process.uids().effective == os.getuid() and any(
                    row.laddr and row.raddr and (row.laddr.port, row.raddr.port) == (client, service)
                    for row in process.net_connections("tcp")):
                return True
        except (psutil.Error, OSError, RuntimeError):
            # On macOS proc_pidinfo can fail between psutil's two descriptor
            # reads. This process proves nothing. Keep looking for the exact
            # pair of ports owned by this account.
            continue
    return False


def _windows_account(client: int, service: int) -> str:
    import psutil
    pids = {row.pid for row in psutil.net_connections("tcp")
            if row.pid and row.laddr and (row.laddr.port, row.raddr.port if row.raddr else 0) == (client, service)}
    kinds = {_windows_process_account(pid) for pid in pids}
    return next((kind for kind in (OTHER, SYSTEM, UNKNOWN, OWNER) if kind in kinds), UNKNOWN)


def _windows_process_account(pid: int) -> str:
    import psutil
    if pid == os.getpid():
        return OWNER
    try:
        if psutil.Process(pid).username().casefold() == psutil.Process().username().casefold():
            return OWNER
    except (psutil.Error, OSError):
        pass  # another account's program, or one running as administrator, does not say who runs it; nor does a work
        # account's while its company's server cannot be reached
    # The sign-in session does: services live in session 0, and every person signed in to this PC has their own.
    theirs, ours = _windows_session(pid), _windows_session(os.getpid())
    if theirs is None:
        return UNKNOWN
    return SYSTEM if theirs == 0 else OWNER if theirs == ours else OTHER


def _windows_session(pid: int) -> int | None:
    import csv
    import subprocess
    tasklist = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "tasklist.exe")
    try:
        listed = subprocess.run([tasklist, "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    # "name","pid","session name","session number","memory"
    row = next((row for row in csv.reader(listed.splitlines()) if len(row) > 3 and row[1] == str(pid)), None)
    return int(row[3]) if row and row[3].isdigit() else None
