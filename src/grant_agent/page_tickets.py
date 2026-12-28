"""An address with a ticket: one page or file that Neyvia's desktop window shows by its address.

That window's page is another site than this service, so a frame, picture, sound, video or link in it carries no sign-in.
Its signed-in page asks for such an address (GET /api/app-address?page=...). The ticket in it opens exactly that one address,
only by GET, for a short time, and only for the program that asked, on the same device. It stops with the sign-in it came
from. It is kept in memory, taken off the request before any route sees the address, and never written down."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import urlsplit

SECONDS = 120  # to its first use
OPEN_SECONDS = 900  # counted again from each use: a film that was paused a while asks for the part it goes on with
LONGEST = 3600
MOST = 2048
NAME = "pageTicket"
# A browser writes these so when it asks for an address; encodeURIComponent leaves the one in "Tom's photo.png" as it is.
_AS_ASKED = str.maketrans({"'": "%27", '"': "%22", "<": "%3C", ">": "%3E"})
# Files and pages that show one thing. None of Neyvia's own screens (an update's preview is one), no list, no setting, no
# live picture of the screen: the window fetches those with its sign-in.
PAGES = frozenset({
    "/api/artifact", "/api/connected-chat-media", "/api/gamedev/browser", "/api/project-files/download", "/api/project-files/archive",
    "/api/apps/pdf/file", "/api/ui/files/raw", "/api/ui/devices/raw", "/api/ui/desk/file", "/api/ui/image-file", "/api/ui/team/capture",
    "/api/ui/preview/file", "/api/ui/landing-clips/file",
})
_tickets: OrderedDict[str, dict] = OrderedDict()
_scenes: OrderedDict[str, tuple[str, str, str]] = OrderedDict()
_lock = threading.Lock()


def one_page(address: str) -> bool:
    """Whether this is the address of one page or file that a ticket can open."""
    try:
        page = urlsplit(address)
    except ValueError:
        return False
    return (not page.scheme and not page.netloc and not page.fragment and page.path in PAGES and NAME not in address
            and address.isascii() and address.isprintable() and " " not in address)


def _asker(handler) -> tuple:
    from .local_caller import forwarded
    return handler.client_address[0], forwarded(handler.headers), str(handler.headers.get("User-Agent") or "")


def give(root, handler, address: str, session: str, *, own_tab: bool = False) -> str:
    """The address with its ticket, for the window that sent this request and is signed in with ``session``. ``own_tab``: a
    link or download, which another program may open, so the first one that does is the only one."""
    address = address.translate(_AS_ASKED)
    device, passed_on, program = _asker(handler)
    now, token = time.monotonic(), secrets.token_urlsafe(32)
    with _lock:
        for old in [name for name, row in _tickets.items() if row["until"] <= now]:
            del _tickets[old]
        while len(_tickets) >= MOST:
            _tickets.popitem(last=False)
        _tickets[token] = {"root": str(Path(root).resolve()), "address": address, "session": session, "device": (device, passed_on),
                           "program": None if own_tab else program, "ownTab": own_tab, "until": now + SECONDS, "last": now + LONGEST}
    return f"{address}{'&' if '?' in address else '?'}{NAME}={token}"


def carries_one(address: str) -> bool:
    return f"{NAME}=" in address


def redeem(root, handler) -> bool:
    """Take the ticket off this GET. True: the request goes on as the signed-in window's own, for that one address."""
    from .local_caller import OTHER, foreign_page, peer_account
    asked, _, token = handler.path.rpartition(f"{NAME}=")
    handler.path = asked[:-1] or "/"
    handler.requestline = f"GET {handler.path}"  # nothing that prints a request may print the ticket
    device, passed_on, program = _asker(handler)
    row = _tickets.get(token)
    if not row or (row["root"], row["address"], row["device"]) != (str(Path(root).resolve()), handler.path, (device, passed_on)):
        return False
    # The window's frames and pictures name no origin, or its own; opened as a page of its own is only a link or download.
    if (handler.headers.get("Origin") and foreign_page(handler.headers)
            or handler.headers.get("Sec-Fetch-Dest") == "document" and not row["ownTab"]):
        return False
    if device in {"127.0.0.1", "::1"} and not passed_on and peer_account(handler) == OTHER:
        return False
    now = time.monotonic()
    with _lock:
        # On a Mac the system's own player asks for a film, under its own name.
        if row["until"] <= now or row["program"] not in {None, program} and not program.startswith("AppleCoreMedia/"):
            return False
        row["program"] = row["program"] or program
        row["until"] = min(now + OPEN_SECONDS, row["last"])
    handler._neyvia_page_ticket = (handler.headers, row["session"])
    return True


def session_of(handler) -> str:
    """The sign-in behind the ticket that opened this request, or nothing."""
    opened = getattr(handler, "_neyvia_page_ticket", None)
    return opened[1] if opened and opened[0] is handler.headers else ""


def framed_by() -> str:
    """Who may put such a page in a frame: Neyvia's own page and its desktop window, and no other site."""
    from .local_caller import DESKTOP_SHELL_ORIGINS
    return " ".join(["frame-ancestors 'self'", *sorted(DESKTOP_SHELL_ORIGINS)])


def scene_key(root, project, session: str) -> str:
    """What the 3D scene's own page shows for its later requests: it reads and saves that one project's scene, no more."""
    key = secrets.token_urlsafe(32)
    with _lock:
        while len(_scenes) >= 64:
            _scenes.popitem(last=False)
        _scenes[key] = (str(Path(root).resolve()), str(project), session)
    return key


def scene_of(backend, key: str) -> str:
    """The project folder a scene page may work in, as long as the sign-in that opened it lasts."""
    with _lock:
        row = _scenes.get(str(key or ""))
        if row:
            _scenes.move_to_end(key)
    return row[1] if row and row[0] == str(Path(backend.root).resolve()) and backend.web_auth_sessions.lookup(row[2]) else ""
