"""Project preview beside a chat (plan 41 ideas 48, 49, 50, 51, 55, 57).

A chat that starts a local dev server (vite, next, a static server) gets the real page beside it, at desktop and
phone width, through a small loopback proxy owned by this service. The proxy forwards every request, event stream and
the hot reload websocket, says the dev server's own address where the page would say the proxy's (Host, Origin,
Referer; another page's origin stays what it is), and adds one thing to HTML pages: the preview bridge (project_preview_bridge.js), which
talks to Neyvia only by postMessage (point and ask, feel tuning, build error and update notices, step recording).

Source locations are exact only when the compiler supplied them: for React dev builds the proxy wraps `jsxDEV` in the
pre-bundled `react/jsx-dev-runtime` so every host element carries `data-nx-src="file:line:col"` from the JSX source
the compiler already passes. The user's project files are never edited. Pages without that tag get text matches,
labelled likely, never exact.

Before/after: while a preview is open, a watcher hashes the project's source files. Each settled source identity is
captured once at desktop 1440 and phone 390 by the browser this computer has, hidden (installed_browser.py); a change
pairs the capture of the previous identity with the new one. A side that is missing, blank or a build error is
recorded as such and never paired with a substitute.

What a preview may touch: it opens only for a chat, on that chat's own project folder (asked of the broker, never
taken from the request), and only for a dev server whose listening process the system says runs in that folder; an
address the chat printed proves nothing and is not enough. Neyvia's own services are refused. Every connection the
proxy opens to the dev server is checked before anything is sent on it: the process holding the server end of that
very connection must be the one bound at open (same id and start time) or a dev server restarted in the project
folder; another program, or one the system will not name, gets nothing. Captures and recordings use that same proxy,
so their requests have the same connection checks. The proxy answers only
its own page and a browser that opens it, called by this computer's own name, and only Neyvia's page may frame it.
It never passes the owner's credentials on (Cookie, Authorization) and drops Set-Cookie from page
and websocket handshake answers alike, because cookies on 127.0.0.1 are shared by every port, Neyvia's sign-in
included. Only plain files inside the project are read for source identity and locations: links, junctions and
other reparse points are skipped. Messages between the page and Neyvia go to and are
accepted from one exact origin on each side. Captures and clips are served only when a capture index or clip
receipt names the file. Every operation after open names the open preview, so its project and address are bound.

Off switches: NEYVIA_PROJECT_PREVIEW=0 (no proxy: the chat shows the plain owned-browser page as before),
NEYVIA_PREVIEW_SOURCE_TAGS=0 (no source tags), NEYVIA_PREVIEW_CAPTURES=0 (no before/after),
NEYVIA_DEMO_CLIPS=0 (no clip recording).
"""
from __future__ import annotations

import hashlib
import base64
from html import escape as escape_html
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
from stat import S_ISLNK
import struct
import subprocess
import sys
import threading
import time
import queue
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .browser_site_policy import own_ports
from .durability import atomic_write_json
from .local_pages import tcp_connections
from .state_recovery import read_quietly, read_saved

BRIDGE_JS = Path(__file__).with_name("project_preview_bridge.js")
SERVICE_PORTS = {47881}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".vite", ".neyvia", ".next", "coverage", "__pycache__", ".turbo",
             ".cache", "out", ".svelte-kit", ".parcel-cache", "target"}
SOURCE_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".css", ".scss", ".sass", ".less", ".html", ".vue",
               ".svelte", ".json", ".svg", ".md", ".mdx"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_FILES = 4000
MAX_FILE_BYTES = 2 * 1024 * 1024
SETTLE_S = 1.5
IDLE_PREVIEW_S = 600      # a preview nobody has pinged for 10 min is closed with its proxy
HOLD_TTL_S = 150          # a view that stopped pinging (window closed or crashed) lets go after 2.5 min
IDLE_BROWSER_S = 120      # the capture browser closes after 2 min without work
DEVICES = {"desktop": {"width": 1440, "height": 900, "scale": 1, "mobile": False},
           "phone": {"width": 390, "height": 844, "scale": 2, "mobile": True}}
DENSITY = ("compact", "comfortable", "spacious")
CONTRAST = ("soft", "normal", "high")
MOTION = (0, 0.5, 1, 1.5, 2)
DEFAULT_FEEL = {"density": "comfortable", "motion": 1, "contrast": "normal"}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding",
       "upgrade", "content-length", "content-encoding"}
CREDENTIALS = {"cookie", "authorization", "proxy-authorization"}   # the owner's, never passed to a project's server
RESPONSE_CREDENTIALS = {"set-cookie", "set-cookie2"}   # a project server's, never set on 127.0.0.1
REPARSE_POINT = 0x400   # FILE_ATTRIBUTE_REPARSE_POINT: junctions, symlinks, mount points
ORIGIN = re.compile(r"^(?:https?|tauri)://[A-Za-z0-9.\-\[\]:]+$")
NAME =re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
RUNTIME_PATH = re.compile(r"^/(?:[^?]*/)?deps/react_jsx-dev-runtime\.js(?:\?|$)")
RUNTIME_EXPORT = re.compile(r"export default (require_[A-Za-z0-9_$]+)\(\);")
SOURCE_WRAP = (
    ";(function(rt){var orig=rt&&rt.jsxDEV;if(typeof orig!=='function'||orig.__nxSource)return;"
    "var wrapped=function(type,props,key,isStatic,source,self){"
    "if(typeof type==='string'&&source&&source.fileName&&props&&typeof props==='object'&&!('data-nx-src' in props)){"
    "props=Object.assign({},props);props['data-nx-src']=source.fileName+':'+source.lineNumber+':'+source.columnNumber;}"
    "return orig.call(this,type,props,key,isStatic,source,self);};wrapped.__nxSource=true;rt.jsxDEV=wrapped;})(__nxRuntime);"
)


def _on(name: str) -> bool:
    return os.environ.get(name, "1").strip().lower() not in {"0", "false", "off", "no"}


def enabled() -> dict:
    return {"preview": _on("NEYVIA_PROJECT_PREVIEW"), "sourceTags": _on("NEYVIA_PREVIEW_SOURCE_TAGS"),
            "captures": _on("NEYVIA_PREVIEW_CAPTURES"), "clips": _on("NEYVIA_DEMO_CLIPS")}


def _now() -> float:
    return round(time.time(), 3)


# ---- where things are kept -------------------------------------------------------------------------------------

def _store(root: Path) -> Path:
    return Path(root) / ".neyvia" / "project-preview"


def project_key(project: str | Path) -> str:
    text = str(Path(project).resolve()).replace("\\", "/").casefold()
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _project_dir(root: Path, project: Path) -> Path:
    folder = _store(root) / project_key(project)
    folder.mkdir(parents=True, exist_ok=True)
    meta = folder / "project.json"
    if not meta.exists():
        atomic_write_json(meta, {"project": str(Path(project).resolve()), "key": project_key(project), "createdAt": _now()})
    return folder


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _captures(root: Path, folder: Path, read=read_quietly) -> dict:
    empty = {"captures": {}, "changes": [], "lastIdentity": None}
    return read(folder / "captures.json", root, "The list of earlier pictures of one preview could not be read, so it starts "
                "again. The pictures themselves are kept.", instead=empty,
                whole=lambda saved: isinstance(saved.get("captures"), dict) and isinstance(saved.get("changes"), list)) or empty


class ChatBinding:
    """What the service knows about a chat, asked when a preview opens: its folder, and the ports of Neyvia's own
    services."""

    def __init__(self, folder_of, service_ports=()):
        self.folder_of, self.service_ports = folder_of, set(service_ports) | SERVICE_PORTS


def broker_binding(broker, service_port: int | None = None) -> ChatBinding:
    def folder_of(session_id: str):
        try:
            return broker.session_cwd(session_id)
        except Exception:  # noqa: BLE001 - an unknown chat has no folder
            return None

    return ChatBinding(folder_of, {service_port} if service_port else ())


def _chat_folder(binding: ChatBinding | None, args: dict) -> tuple[str, Path]:
    session_id = str(args.get("sessionId") or "").strip()
    if binding is None or not session_id:
        raise ValueError("A preview opens beside a chat; name the chat")
    raw = binding.folder_of(session_id)
    folder = Path(raw).resolve() if raw else None
    if folder is None or not folder.is_dir():
        raise ValueError("This chat has no project folder on this PC, so there is nothing of it to preview")
    if args.get("project"):
        asked = Path(str(args["project"])).expanduser().resolve()
        if not asked.is_dir() or not (asked == folder or _within(folder, asked)):
            raise ValueError("That folder is not this chat's project folder")
        folder = asked
    return session_id, folder


def _process(pid: int) -> dict:
    import psutil
    process = psutil.Process(pid)
    try:
        cwd = process.cwd()
    except psutil.Error:
        cwd = None
    return {"pid": pid, "created": process.create_time(), "cwd": cwd, "cmdline": " ".join(process.cmdline())[:400]}


def _listener(port: int, folder: Path | None = None) -> dict | None:
    """The process listening on a local port: its id, start time, folder and command line. None when nothing listens
    or the system will not say; a folder it will not say is None. Two programs can hold one port on different addresses
    (a Mac's AirPlay receiver has 5000 and 7000 beside a dev server on 127.0.0.1): one that runs in ``folder`` is named
    before any other. Which of them answers is asked again for every connection."""
    first = None
    try:
        import psutil
        for pid in dict.fromkeys(pid for pid, row in tcp_connections() if pid and row.laddr and row.laddr.port == port and (
                row.status == psutil.CONN_LISTEN or (row.status == psutil.CONN_NONE and not row.raddr))):
            found = _process(pid)
            if folder is None or _in_folder(found, folder):
                return found
            first = first or found
    except Exception:  # noqa: BLE001 - unknown stays unknown, and an unknown listener is not trusted
        return None
    return first


def _end(address) -> tuple[str, int]:
    """One end of a connection, an IPv4 address always written as one: a server open on IPv4 and IPv6 at once (Next,
    plain Node) lists 127.0.0.1 as ::ffff:127.0.0.1, and on a Mac as ::127.0.0.1."""
    ip = ipaddress.ip_address(str(address[0]).split("%")[0])
    if ip.version == 6:
        ip = ip.ipv4_mapped or (ipaddress.IPv4Address(int(ip)) if 1 < int(ip) < 2 ** 32 else ip)
    return str(ip), address[1]


def _connection_owner(sock) -> dict | None:
    """The process holding the server end of this very connection (Windows attributes it to the listening process as
    soon as the connection is made, before it is accepted). None when the system will not say."""
    try:
        mine, theirs = _end(sock.getsockname()), _end(sock.getpeername())
        # Linux may expose the accepted socket's PID a moment after connect, and a Mac only once the server accepted
        # it, which a busy dev server does late. Wait for attribution without sending any request bytes.
        deadline = time.monotonic() + (2.0 if sys.platform == "darwin" else 0.25)
        while True:
            for pid, row in tcp_connections():
                if pid and row.laddr and row.raddr and _end(row.laddr) == theirs and _end(row.raddr) == mine:
                    return _process(pid)
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
    except Exception:  # noqa: BLE001 - unknown stays unknown, and an unknown owner authorizes nothing
        return None
    return None


NEYVIA_PROCESS = re.compile(r"grant_agent|run_web_backend|neyvia_ui", re.I)


def _in_folder(listener: dict | None, folder: Path) -> bool:
    cwd = listener and listener.get("cwd")
    return bool(cwd) and not NEYVIA_PROCESS.search(listener.get("cmdline") or "") and (Path(cwd).resolve() == folder or _within(folder, Path(cwd)))


def _chat_server(binding: ChatBinding, session_id: str, folder: Path, port: int) -> tuple[str, dict]:
    """Why this address may be shown for this chat and the process that answers on it, or ValueError. Only a process
    the system says runs in the chat's folder: an address the chat printed or mentioned proves nothing about who
    answers on it now."""
    if port in binding.service_ports:
        raise ValueError("That port is Neyvia itself, not a project's dev server")
    listener = _listener(port, folder)
    if listener is None:
        raise ValueError("Nothing on this PC is listening on that address yet (or the system will not say which "
                         "program is), so it is not shown. Start the dev server in the chat, then open it again")
    if NEYVIA_PROCESS.search(listener["cmdline"]):
        raise ValueError("That port is a Neyvia service, not a project's dev server")
    if not listener.get("cwd"):
        raise ValueError("The system will not say which folder the program on that address runs in, so it is not "
                         "treated as this chat's dev server")
    if not _in_folder(listener, folder):
        raise ValueError("Only a dev server running in this chat's project folder can be shown beside it: the program "
                         "on that address runs somewhere else")
    return "listening process runs in this chat's folder", {"pid": listener["pid"], "created": listener["created"]}


def _origins(raw) -> set[str]:
    values = raw if isinstance(raw, (list, tuple, set)) else [raw]
    return {str(value).rstrip("/") for value in values if value and ORIGIN.match(str(value).rstrip("/"))}


def _loopback_url(raw: str) -> tuple[str, int, str]:
    parts = urlsplit(str(raw or "").strip())
    if parts.scheme != "http" or not parts.hostname or not parts.port:
        raise ValueError("The preview needs a local http address with a port, such as http://127.0.0.1:5173/")
    host = parts.hostname
    try:
        loop = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loop = False
    if not loop:
        raise ValueError("Only a dev server on this PC (localhost or 127.0.0.1) can be previewed here")
    if parts.port in SERVICE_PORTS | own_ports():
        raise ValueError("That port is Neyvia itself, not a project's dev server")
    return ("127.0.0.1" if host == "localhost" else host), parts.port, (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


# ---- source identity ---------------------------------------------------------------------------------------------

def _linked(path) -> bool:
    """A symlink, junction or other reparse point (or something unreadable): it can lead outside the project, so it is
    never followed or read."""
    try:
        info = os.lstat(path)
    except OSError:
        return True
    return S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & REPARSE_POINT)


def _source_files(project: Path) -> list[Path]:
    """The project's own source files: plain files inside the project, reached without crossing a link."""
    root = Path(project).resolve()
    found = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".") and not _linked(os.path.join(folder, d)))
        for name in sorted(files):
            path = Path(folder) / name
            if Path(name).suffix.lower() in SOURCE_EXTS | IMAGE_EXTS and name not in {"package-lock.json", "pnpm-lock.yaml", "yarn.lock"} \
                    and not _linked(path) and _within(root, path):
                found.append(path)
                if len(found) >= MAX_FILES:
                    return found
    return found


def stat_signature(project: Path) -> str:
    """Cheap: names, sizes and modified times. Only a changed signature pays for content hashes."""
    digest = hashlib.sha256()
    for path in _source_files(project):
        try:
            stat = path.stat()
        except OSError:
            continue
        digest.update(f"{path.relative_to(Path(project).resolve()).as_posix()}|{stat.st_size}|{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def source_identity(project: Path) -> dict:
    """A bounded identity of project source and image bytes; report omissions."""
    files, omitted = {}, []
    candidates = _source_files(project)
    for path in candidates:
        try:
            if path.stat().st_size > (MAX_IMAGE_BYTES if path.suffix.lower() in IMAGE_EXTS else MAX_FILE_BYTES):
                omitted.append(path.relative_to(Path(project).resolve()).as_posix())
                continue
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            files[path.relative_to(Path(project).resolve()).as_posix()] = digest.hexdigest()[:20]
        except OSError:
            omitted.append(path.relative_to(Path(project).resolve()).as_posix())
    whole = hashlib.sha256("\n".join(f"{name}|{sha}" for name, sha in sorted(files.items())).encode()).hexdigest()
    return {"id": whole[:16], "files": files, "at": _now(), "complete": not omitted and len(candidates) < MAX_FILES,
            "omitted": omitted, "fileLimitReached": len(candidates) >= MAX_FILES}


def changed_files(before: dict, after: dict) -> list[str]:
    a, b = before.get("files") or {}, after.get("files") or {}
    return sorted(name for name in set(a) | set(b) if a.get(name) != b.get(name))


# ---- feel (idea 55) ------------------------------------------------------------------------------------------------

def _clean_feel(value: dict) -> dict:
    feel = dict(DEFAULT_FEEL)
    if value.get("density") in DENSITY:
        feel["density"] = value["density"]
    if value.get("contrast") in CONTRAST:
        feel["contrast"] = value["contrast"]
    try:
        motion = float(value.get("motion", feel["motion"]))
    except (TypeError, ValueError):
        motion = feel["motion"]
    feel["motion"] = min(MOTION, key=lambda step: abs(step - motion))
    return feel


_FEEL_DAMAGED = "The look you chose for one preview could not be read, so it is back to normal. Choose it again."


def read_feel(root: Path, project: Path) -> dict:
    saved = read_quietly(_project_dir(root, project) / "feel.json", root, _FEEL_DAMAGED) or {}
    return {"feel": _clean_feel(saved.get("feel") or {}), "updatedAt": saved.get("updatedAt"),
            "previous": saved.get("previous"), "default": dict(DEFAULT_FEEL)}


def write_feel(root: Path, project: Path, feel: dict, *, keep_previous: bool = False) -> dict:
    path = _project_dir(root, project) / "feel.json"
    saved = read_saved(path, root, _FEEL_DAMAGED) or {}
    record = {"feel": _clean_feel(feel), "updatedAt": _now(),
              "previous": saved.get("feel") if keep_previous else saved.get("previous")}
    atomic_write_json(path, record)
    return read_feel(root, project)


def feel_prompt(root: str | Path | None, folder: str | Path | None) -> str:
    """The feel note for every turn of a chat working in a project whose preview feel was chosen (wave 42): before,
    only a point-and-ask request carried it, so a later chat in the same project did not know. Reads only (no folder is
    created); the chat's folder or the nearest of its parents with a saved choice. NEYVIA_PREVIEW_FEEL_PROMPT=0 is off."""
    if not root or not folder or os.environ.get("NEYVIA_PREVIEW_FEEL_PROMPT", "1") == "0":
        return ""
    try:
        place = Path(folder).expanduser().resolve()
        for candidate in [place, *list(place.parents)[:4]]:
            saved = _read(_store(Path(root)) / project_key(candidate) / "feel.json", None)
            if saved:
                return feel_note(saved.get("feel") or {})
    except (OSError, ValueError):
        return ""
    return ""


def feel_note(feel: dict) -> str:
    """What an agent is told so its next change keeps the user's choice. Empty when nothing differs from default."""
    feel = _clean_feel(feel or {})
    if feel == DEFAULT_FEEL:
        return ""
    parts = []
    if feel["density"] != "comfortable":
        parts.append(f"density {feel['density']} ({'tighter spacing and smaller gaps' if feel['density'] == 'compact' else 'roomier spacing'})")
    if feel["motion"] == 0:
        parts.append("reduced motion (no animations or transitions; honour prefers-reduced-motion)")
    elif feel["motion"] != 1:
        parts.append(f"motion at {feel['motion']}x speed ({'slower, calmer' if feel['motion'] < 1 else 'quicker'} animations)")
    if feel["contrast"] != "normal":
        parts.append(f"contrast {feel['contrast']}")
    return ("Preview feel the user chose for this project (keep it in any change you make, and do not undo it): "
            + "; ".join(parts) + ".")


# ---- the proxy -----------------------------------------------------------------------------------------------------

def inject_bridge(html: str, key: str) -> str:
    tag = f'<script src="/__nx_preview/bridge.js?k={key}"></script>'
    if "/__nx_preview/bridge.js" in html:
        return html
    match = re.search(r"<head[^>]*>", html, re.I)
    if match:
        return html[:match.end()] + tag + html[match.end():]
    return tag + html


def tag_runtime(js: str) -> tuple[str, bool]:
    match = RUNTIME_EXPORT.search(js)
    if not match:
        return js, False
    replacement = f"const __nxRuntime = {match.group(1)}();\n{SOURCE_WRAP}\nexport default __nxRuntime;"
    return js[:match.start()] + replacement + js[match.end():], True


DOWN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Dev server not answering</title></head>
<body style="font:15px system-ui;margin:0;display:grid;place-items:center;height:100vh;color:#334">
<div data-nx-preview-down="1" style="max-width:32em;padding:24px"><strong>The dev server is not answering.</strong>
<p>{detail}</p></div></body></html>"""
FOREIGN_DETAIL = ("A different program, not running in this chat's project folder, now answers on {url}, so it is not "
                  "shown here. Start the project's dev server again in the chat.")
UNKNOWN_DETAIL = ("Neyvia could not tell which program answered on {url}, so nothing from it is shown here. "
                  "Try again; if it persists, open the page in the browser instead.")
MAX_HANDSHAKE = 16384


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "NeyviaPreview/1"

    def log_message(self, *_args):  # quiet: the service log is for the service
        return

    def _another_site_asks(self) -> bool:
        """Whether this request is some other page's. The dev server's own check of the name it is called by cannot see
        that: the proxy calls it by its right name. A page that a browser opens (the frame beside the chat, a link) is
        let through; which pages may frame it, end_headers says."""
        names = {f"{name}:{self.server.server_address[1]}" for name in ("127.0.0.1", "localhost")}
        host = str(self.headers.get("Host") or "").strip().lower()
        if host not in names:
            return True  # another name that leads here: that name's site could read everything
        origin = self.headers.get("Origin")
        site = str(self.headers.get("Sec-Fetch-Site") or "none").strip().lower()
        if origin is not None and origin.strip().lower() == "null":
            # A form of the page itself, when the site sends Referrer-Policy: no-referrer. A sandboxed page and another
            # site say "null" as well, but the browser then never says same-origin, and no page can write that header.
            return site != "same-origin"
        if origin is not None:
            return origin.strip().lower() != f"http://{host}"
        return (site not in {"none", "same-origin"}
                and str(self.headers.get("Sec-Fetch-Mode") or "").lower() != "navigate")

    def end_headers(self):
        self.send_header("Content-Security-Policy", " ".join(["frame-ancestors 'self'", *sorted(self.server.preview.hosts)]))
        super().end_headers()

    def _bridge(self):
        preview = self.server.preview
        config = {"key": preview.key, "id": preview.id, "sourceTags": preview.tag_sources, "hosts": sorted(preview.hosts)}
        body = (f"window.__NX_PREVIEW__={json.dumps(config)};\n"
                + BRIDGE_JS.read_text(encoding="utf-8")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _down(self, error: OSError):
        preview = self.server.preview
        preview.last_error = {"kind": "server-down", "detail": str(error), "at": _now()}
        return self._page(502, f"{preview.upstream} refused the connection ({error.__class__.__name__}). "
                               "Start it again in the chat, then try again here.")

    def _page(self, status: int, detail: str):
        data = inject_bridge(DOWN_PAGE.format(detail=escape_html(detail)), self.server.preview.key).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _named_to_upstream(self, name: str, value: str) -> str:
        """A request header as the dev server must see it: this preview's own address becomes the dev server's, because
        many check that a request comes from their own page. Another page's request does not come this far (_another_site_asks)."""
        preview, name = self.server.preview, name.lower()
        if name == "host":
            return preview.upstream_host
        if name in {"origin", "referer"}:
            for own in preview.own_hosts:
                rest = value.removeprefix(f"http://{own}")
                if rest != value and (not rest or name == "referer" and rest.startswith("/")):
                    return f"http://{preview.upstream_host}{rest}"
        return value

    def _tunnel(self):
        preview = self.server.preview
        try:
            upstream, allowed = preview.connect(10)
        except OSError as error:
            return self._down(error)
        if not allowed:
            upstream.close()
            return self._page(502, preview.refusal())
        lines = [f"{self.command} {self.path} {self.request_version}"]
        for name, value in self.headers.items():
            if name.lower() in CREDENTIALS:
                continue  # the owner's sign-in stays with Neyvia
            lines.append(f"{name}: {self._named_to_upstream(name, value)}")
        upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        # The handshake answer is read and filtered before anything is piped: its Set-Cookie would land on 127.0.0.1
        # (every port, Neyvia's included) just like a page's. Only a real switch to websocket is tunnelled.
        head = b""
        try:
            while b"\r\n\r\n" not in head and len(head) <= MAX_HANDSHAKE:
                chunk = upstream.recv(4096)
                if not chunk:
                    break
                head += chunk
        except OSError:
            head = b""
        if b"\r\n\r\n" not in head:
            upstream.close()
            return self._page(502, f"{preview.upstream} did not answer the live-reload connection with a readable handshake.")
        raw_head, rest = head.split(b"\r\n\r\n", 1)
        answer = raw_head.decode("latin-1").split("\r\n")
        kept = [line for line in answer[1:] if line.split(":", 1)[0].strip().lower() not in RESPONSE_CREDENTIALS]
        status = re.match(r"HTTP/1\.[01] (\d{3})", answer[0])
        switched = bool(status) and status.group(1) == "101" and any(
            line.split(":", 1)[0].strip().lower() == "upgrade" and "websocket" in line.lower() for line in kept)
        if not switched:
            upstream.close()
            # A refusal keeps its status (without its cookies); anything else, including a 101 that is not websocket, is 502.
            self.send_response(int(status.group(1)) if status and status.group(1) != "101" else 502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.close_connection = True
            return None
        client = self.connection
        client.sendall(("\r\n".join([answer[0], *kept]) + "\r\n\r\n").encode("latin-1") + rest)
        upstream.settimeout(None)
        client.settimeout(None)

        def pipe(source, target):
            try:
                while True:
                    chunk = source.recv(65536)
                    if not chunk:
                        break
                    target.sendall(chunk)
            except OSError:
                pass
            finally:
                for sock in (source, target):
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        other = threading.Thread(target=pipe, args=(upstream, client), daemon=True)
        other.start()
        pipe(client, upstream)
        other.join(timeout=5)
        upstream.close()
        self.close_connection = True

    def _forward(self):
        preview = self.server.preview
        if self._another_site_asks():
            self.close_connection = True
            return self.send_error(403, "This preview answers only its own page and Neyvia")
        preview.touched = time.time()
        if self.path.startswith("/__nx_preview/bridge.js"):
            return self._bridge()
        if "websocket" in str(self.headers.get("Upgrade", "")).lower():
            return self._tunnel()
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {name: self._named_to_upstream(name, value) for name, value in self.headers.items()
                   if name.lower() not in HOP | CREDENTIALS | {"host"}}
        headers["Accept-Encoding"] = "identity"
        try:
            sock, allowed = preview.connect(60)
        except OSError as error:
            return self._down(error)
        headers["Host"] = preview.upstream_host
        connection = http.client.HTTPConnection(preview.host, preview.port, timeout=60)
        connection.sock = sock
        try:
            # Nothing is sent before the program on the other end of this very connection is known to be the chat's.
            if not allowed:
                return self._page(502, preview.refusal())
            try:
                connection.request(self.command, self.path, body=body, headers=headers)
                response = connection.getresponse()
                page = response.status == 200 and "text/html" in (response.getheader("Content-Type") or "").lower()
                runtime = response.status == 200 and not page and preview.tag_sources and bool(RUNTIME_PATH.match(self.path))
                data = response.read() if page or runtime else b""
            except OSError as error:
                return self._down(error)
            if not (page or runtime):
                return self._relay(response, sock)
            if page:
                data = inject_bridge(data.decode("utf-8", errors="replace"), preview.key).encode()
            else:
                text, tagged = tag_runtime(data.decode("utf-8", errors="replace"))
                preview.runtime_tagged = preview.runtime_tagged or tagged
                if tagged:
                    data = text.encode()
            self._head(response, str(len(data)))
            if self.command != "HEAD":
                self.wfile.write(data)
        finally:
            connection.close()

    def _head(self, response, length: str | None):
        self.send_response(response.status, response.reason)
        for name, value in response.getheaders():
            lower = name.lower()
            # Embedding the page is the point of the preview: its own frame refusals are dropped on this loopback copy
            # only, and end_headers names Neyvia's page as the one that may.
            # Set-Cookie is dropped too: a cookie set for 127.0.0.1 would reach every local port, Neyvia's included.
            if lower in HOP or lower in {"x-frame-options", "content-security-policy"} or lower in RESPONSE_CREDENTIALS:
                continue
            self.send_header(name, value)
        if length is not None:
            self.send_header("Content-Length", length)
        self.end_headers()

    def _relay(self, response, upstream):
        """Pass an answer on as it arrives: an event stream has no end, and a big file need not fit in memory. Without a
        length the end of the connection is the end of the answer."""
        length = None if response.chunked else response.getheader("Content-Length")
        self._head(response, length)
        if self.command == "HEAD" or response.status in (204, 304):
            return
        left = int(length) if length and length.isdigit() else None
        if left is None:
            upstream.settimeout(None)  # a quiet stream is not a broken one

            def leave_with_the_page():  # nothing may ever be written to a quiet stream, so listen for the page going away
                try:
                    while self.connection.recv(4096):
                        pass
                except OSError:
                    pass
                try:
                    upstream.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            threading.Thread(target=leave_with_the_page, daemon=True).start()
        cut = False
        try:
            while left != 0:
                try:
                    chunk = response.read1(65536 if left is None else min(65536, left))
                except (OSError, http.client.HTTPException):
                    cut = True
                    break
                if not chunk:
                    break
                self.wfile.write(chunk)
                if left is not None:
                    left -= len(chunk)
        finally:
            try:
                if cut:  # the dev server stopped halfway: a reset, so the page does not take half an answer for a whole one
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if os.name == "nt" else "ii", 1, 0))
                    self.connection.shutdown(socket.SHUT_RD)  # the listening thread stops
                    self.connection.close()
                elif left is None:
                    self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            response.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _forward


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], ConnectionError):
            return  # the frame reloaded or closed mid-response: normal for a live preview, not worth a traceback
        super().handle_error(request, client_address)


class Preview:
    def __init__(self, root: Path, project: Path, url: str, session_id: str, basis: str = "", hosts=(), owner=None):
        self.root, self.project, self.upstream, self.session_id = Path(root), project, url, session_id
        self.basis, self.hosts = basis, set(hosts)
        self.owner, self.foreign = owner, None   # the process the proxy forwards to; the last refused one
        self.owner_lock = threading.Lock()
        self.holders: dict[str, float] = {}   # view token -> last ping (two windows, a remounted pane); closes at none
        self.host, self.port, self.path = _loopback_url(url)
        # "localhost" is 127.0.0.1 for one server and only ::1 for another (Vite's default where IPv6 comes first).
        self.addresses = ("127.0.0.1", "::1") if urlsplit(url).hostname == "localhost" else (self.host,)
        self.key = secrets.token_urlsafe(18)
        self.id = "pv-" + secrets.token_hex(6)
        self.tag_sources = enabled()["sourceTags"]
        self.runtime_tagged = False
        self.last_error = None
        self.touched = time.time()
        self.opened_at = _now()
        self.server = _Server(("127.0.0.1", 0), _Handler)
        self.server.preview = self
        self.thread = threading.Thread(target=self.server.serve_forever, name=f"preview-proxy-{self.id}", daemon=True)
        self.thread.start()
        self.watcher = _Watcher(self) if enabled()["captures"] else None
        self.visual = None
        self.visual_lock = threading.Lock()
        self.review_lock = threading.Lock()

    @property
    def own_hosts(self) -> tuple[str, str]:
        """What a browser on this PC calls this preview."""
        port = self.server.server_address[1]
        return f"127.0.0.1:{port}", f"localhost:{port}"

    @property
    def upstream_host(self) -> str:
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"

    def connect(self, timeout: float) -> tuple[socket.socket, bool]:
        """A new connection to the dev server, and whether the program on its other end may be shown. When its name has
        two addresses, the one that answered last comes first, and another program on one of them is passed over."""
        sock = failed = None
        known = self.last_error
        for host in (self.host, *(row for row in self.addresses if row != self.host)):
            try:
                answered = socket.create_connection((host, self.port), timeout=timeout)
            except OSError as error:
                failed = error
                continue
            passed_over, sock = sock, answered
            if passed_over:
                passed_over.close()
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if self.authorize(sock):
                self.host = host
                if passed_over:
                    self.last_error = known  # nothing is wrong: the other program was never shown
                return sock, True
        if sock is None:
            raise failed
        return sock, False

    def _judge(self, found: dict | None) -> bool:
        """Whether this process may be shown: the one bound at open (same id and start time), or a dev server the chat
        restarted in the project folder, which is then bound. Unknown or anything else: no, and the reason is kept."""
        with self.owner_lock:
            if found and self.owner and (found["pid"], found["created"]) == (self.owner["pid"], self.owner["created"]):
                self.foreign = None
                return True
            if found and _in_folder(found, self.project):
                self.owner, self.foreign = {"pid": found["pid"], "created": found["created"]}, None
                return True
            self.foreign = {"pid": found["pid"] if found else None, "cwd": (found or {}).get("cwd"), "at": _now()}
            self.last_error = ({"kind": "foreign-listener", "detail": f"process {found['pid']} outside the project now answers "
                                "on this address", "at": _now()} if found else
                               {"kind": "unknown-listener", "detail": "the system did not say which program answered on this "
                                "address", "at": _now()})
            return False

    def authorize(self, sock) -> bool:
        """For one new connection to the dev server: is the program on its other end the chat's dev server?"""
        return self._judge(_connection_owner(sock))

    def owned(self) -> bool:
        """The same question asked of the port's listener right now (captures, which Chrome connects to itself)."""
        found = _listener(self.port, self.project)
        return bool(found) and self._judge(found)

    def refusal(self) -> str:
        if self.foreign and self.foreign.get("pid"):
            return FOREIGN_DETAIL.format(url=self.upstream)
        return UNKNOWN_DETAIL.format(url=self.upstream)

    def live_holds(self) -> dict[str, float]:
        now = time.time()
        self.holders = {hold: seen for hold, seen in self.holders.items() if now - seen <= HOLD_TTL_S}
        return self.holders

    @property
    def proxy_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}{self.path}"

    def view(self) -> dict:
        return {"id": self.id, "key": self.key, "project": str(self.project), "projectKey": project_key(self.project),
                "upstream": self.upstream, "proxyUrl": self.proxy_url, "sessionId": self.session_id, "basis": self.basis, "owner": self.owner,
                "openedAt": self.opened_at, "views": len(self.live_holds()), "sourceTags": "jsx-dev-source" if self.runtime_tagged else
                ("waiting-for-runtime" if self.tag_sources else "off"), "lastError": self.last_error,
                "captures": self.watcher.view() if self.watcher else {"status": "off"},
                "modelFrame": self.visual.latest if self.visual else None}

    def close(self):
        if self.visual:
            self.visual.close()
        if self.watcher:
            self.watcher.stop()
        self.server.shutdown()
        self.server.server_close()


# ---- captures (idea 50) ------------------------------------------------------------------------------------------

def _blank(png: Path) -> bool:
    from PIL import Image, ImageStat
    with Image.open(png) as image:
        stat = ImageStat.Stat(image.convert("L").resize((64, 64)))
    return stat.stddev[0] < 1.5


class _Chrome:
    """One hidden browser per capture thread, opened on demand and closed when idle."""

    def __init__(self):
        self.browser = None
        self.used = 0.0

    def get(self):
        if self.browser is not None and not self.browser.is_connected():
            self.close()  # it was ended from outside
        if self.browser is None:
            from .installed_browser import installed_playwright
            self.browser = installed_playwright().chromium.launch(args=["--disable-gpu"])
        self.used = time.time()
        return self.browser

    def pid(self):
        try:
            return self.browser.process.pid if self.browser and self.browser.process else None
        except Exception:  # noqa: BLE001 - informational only
            return None

    def close_if_idle(self, idle_s: float):
        if self.browser is not None and time.time() - self.used > idle_s:
            self.close()

    def close(self):
        browser, self.browser = self.browser, None
        if browser is not None:
            browser.close()


def _same_origin(first: str, second: str) -> bool:
    try:
        a, b = urlsplit(first), urlsplit(second)
        return (a.scheme, a.hostname, a.port) == (b.scheme, b.hostname, b.port)
    except ValueError:
        return False


def _bound_context(browser, url: str, **options):
    """Capture/record only this preview's top-level page. A redirect or click cannot turn foreign content into proof."""
    context, blocked = browser.new_context(**options), []
    def route(request_route):
        request = request_route.request
        if request.is_navigation_request() and request.frame.parent_frame is None and not _same_origin(request.url, url):
            if not blocked:
                blocked.append(True)  # no foreign URL/query or content retained in the receipt
            request_route.abort('blockedbyclient')
        else:
            request_route.continue_()
    context.route('**/*', route)
    return context, blocked


def _settle_page(page, ready_selector: str = "") -> dict:
    """Read the running page, never HTTP HTML. Apps with delayed hydration can
    expose __NEYVIA_PREVIEW_READY__ (a promise/boolean) or a readiness selector.
    Otherwise require a populated DOM, fonts, images and a quiet render window.
    A quiet DOM is not a claim that every possible lazy component has loaded.
    """
    if ready_selector:
        page.locator(ready_selector).wait_for(state="visible", timeout=15000)
    page.wait_for_function("""() => document.readyState !== 'loading' && document.body &&
      (document.body.innerText.trim() || document.body.querySelector('img,canvas,svg')) &&
      !document.querySelector('[aria-busy=true]') && window.__NEYVIA_PREVIEW_READY__ !== false""", timeout=15000)
    return page.evaluate("""async () => {
      const signal = window.__NEYVIA_PREVIEW_READY__;
      const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error('The page did not become ready')), 12000));
      await Promise.race([Promise.all([signal && typeof signal.then === 'function' ? signal : true,
        document.fonts ? document.fonts.ready : true,
        ...Array.from(document.images).filter(img => img.loading !== 'lazy').map(img => img.complete ? true :
          new Promise(resolve => { img.addEventListener('load', resolve, {once:true}); img.addEventListener('error', resolve, {once:true}); }))]), timeout]);
      await new Promise(resolve => {
        let quiet, max;
        const observer = new MutationObserver(reset);
        function done() { clearTimeout(quiet); clearTimeout(max); observer.disconnect(); resolve(); }
        function reset() { clearTimeout(quiet); quiet = setTimeout(done, 350); }
        observer.observe(document.body, {subtree:true, childList:true, characterData:true});
        reset(); max = setTimeout(done, 2500);
      });
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (document.querySelector('vite-error-overlay')) throw new Error('The preview has a build error');
      return {basis: signal != null ? 'app-ready-signal' : 'settled-rendered-dom', readyAt: Date.now(),
        brokenImages: Array.from(document.images).filter(img => img.complete && !img.naturalWidth).length};
    }""")


class _VisualWorkspace:
    """A preview's persistent model browser. All its objects stay on one
    worker thread; desktop/phone and light/dark keep separate interaction state.
    Closing or idling invalidates refs instead of replaying them in a new page.
    """
    def __init__(self, preview):
        self.preview = preview
        self.jobs = queue.Queue()
        self.closed = False
        self.latest = None
        self.thread = threading.Thread(target=self._run, name=f"preview-model-{preview.id}", daemon=True)
        self.thread.start()

    def request(self, op, args, timeout=60):
        if self.closed:
            raise ValueError("That visual workspace is closed")
        future = Future()
        self.jobs.put((op, dict(args), future))
        return future.result(timeout=timeout)

    def close(self):
        self.closed = True
        self.jobs.put(None)
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=10)

    def _run(self):
        chrome, pages = _Chrome(), {}
        try:
            while True:
                try:
                    job = self.jobs.get(timeout=30)
                except queue.Empty:
                    if time.time() - chrome.used > IDLE_BROWSER_S:
                        for context, *_ in pages.values():
                            context.close()
                        pages.clear()
                        chrome.close()
                    continue
                if job is None:
                    break
                op, args, future = job
                try:
                    result = self._execute(chrome, pages, op, args)
                except Exception as exc:  # a failed action never becomes a success receipt
                    future.set_exception(exc)
                else:
                    future.set_result(result)
        finally:
            for context, *_ in pages.values():
                context.close()
            chrome.close()

    def _execute(self, chrome, pages, op, args):
        preview = self.preview
        source_before = source_identity(preview.project)
        if not preview.owned():
            raise ValueError(preview.refusal())
        device, scheme = str(args.get("device") or "desktop"), str(args.get("colorScheme") or "light")
        if device not in DEVICES or scheme not in {"light", "dark"}:
            raise ValueError("Choose desktop or phone, and light or dark")
        page_key = (device, scheme)
        if pages and not (chrome.browser and chrome.browser.is_connected()):
            pages.clear()  # the hidden browser ended by itself, and its pages with it
        if page_key not in pages:
            if op not in {"observe", "capture", "marks"}:
                raise ValueError("Observe this preview first; references from a closed browser cannot be reused")
            spec = DEVICES[device]
            context, blocked = _bound_context(chrome.get(), preview.proxy_url,
                viewport={"width": spec["width"], "height": spec["height"]}, device_scale_factor=spec["scale"],
                is_mobile=spec["mobile"], has_touch=spec["mobile"], color_scheme=scheme, accept_downloads=False)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)[:400]) if len(errors) < 5 else None)
            page.on("response", lambda response: errors.append(f"Page returned HTTP {response.status}")
                    if response.status >= 400 and response.request.is_navigation_request()
                    and response.frame == page.main_frame and len(errors) < 5 else None)
            page.on("dialog", lambda dialog: dialog.dismiss())
            page.on("popup", lambda popup: popup.close())
            try:
                response = page.goto(preview.proxy_url, wait_until="load", timeout=20000)
                if response and response.status >= 400:
                    raise ValueError(f"Preview returned HTTP {response.status}")
                ready = _settle_page(page, str(args.get("readySelector") or ""))
                self._inside(page, blocked)
            except Exception:
                context.close()
                raise
            pages[page_key] = (context, page, blocked, errors, ready)
        context, page, blocked, errors, ready = pages[page_key]
        chrome.used = time.time()
        self._inside(page, blocked)
        if op in {"reload", "capture"}:
            errors.clear()
            response = page.reload(wait_until="load", timeout=20000)
            if response and response.status >= 400:
                raise ValueError(f"Preview returned HTTP {response.status}")
        if op in {"click", "type", "image"}:
            ref = str(args.get("ref") or "")
            handle = page.evaluate_handle("ref => window.__nxPreviewDOM?.resolve(ref) || null", ref)
            element = handle.as_element()
            if element is None:
                handle.dispose()
                raise ValueError("That element reference is stale or ambiguous. Observe again before acting")
            try:
                if op == "click":
                    element.click(timeout=8000)
                elif op == "type":
                    if not isinstance(args.get("text"), str) or len(args["text"]) > 20000:
                        raise ValueError("Supply text of at most 20000 characters")
                    element.fill(args["text"], timeout=8000)
                else:
                    if not element.evaluate("node => /^(IMG|CANVAS|SVG)$/.test(node.tagName)"):
                        raise ValueError("Choose an image, canvas or SVG reference")
                    if not element.evaluate("node => node.tagName !== 'IMG' || node.complete && node.naturalWidth > 0"):
                        raise ValueError("That image has not loaded")
                    pixels = element.screenshot(type="png", timeout=8000)
                    self._inside(page, blocked)
                    return {"ok": True, "previewId": preview.id, "ref": ref, "device": device, "colorScheme": scheme,
                        "observationKind": "rendered-image", "mimeType": "image/png", "data": base64.b64encode(pixels).decode(),
                        "sha256": hashlib.sha256(pixels).hexdigest(), "bytes": len(pixels)}
            finally:
                handle.dispose()
        if op == "marks":
            return self._marks(page, blocked, device, args)
        ready = _settle_page(page, str(args.get("readySelector") or ""))
        self._inside(page, blocked)
        if errors:
            raise ValueError("The rendered page has an error: " + "; ".join(errors))
        snapshot = page.evaluate("() => window.__nxPreviewDOM && window.__nxPreviewDOM.snapshot()")
        if not snapshot:
            raise ValueError("The running page did not load its Preview bridge; no DOM capture accepted")
        capture_id = "frame-" + secrets.token_hex(8)
        folder = _project_dir(preview.root, preview.project)
        image_path = folder / "frames" / (capture_id + ".png")
        image_path.parent.mkdir(parents=True, exist_ok=True)
        pixels = page.screenshot(path=str(image_path), type="png", full_page=bool(args.get("fullPage")))
        self._inside(page, blocked)
        if _blank(image_path):
            raise ValueError("The page rendered a blank frame")
        source_after = source_identity(preview.project)
        if source_before["id"] != source_after["id"]:
            raise ValueError("The source changed during capture; observe the new rendered page before continuing")
        record = {"ok": True, "previewId": preview.id, "captureId": capture_id, "device": device, "colorScheme": scheme,
            "capturedAt": _now(), "source": source_after, "readiness": ready,
            "screenshot": str(image_path), "sha256": hashlib.sha256(pixels).hexdigest(), "bytes": len(pixels),
            "rendered": True, "observationKind": "rendered-dom", "dom": snapshot, "viewport": page.viewport_size,
            "fullPage": bool(args.get("fullPage")),
            "fileUrl": f"/api/ui/preview/file?kind=frame&project={project_key(preview.project)}&name={image_path.name}"}
        atomic_write_json(image_path.with_suffix(".json"), record)
        self.latest = {key: record[key] for key in ("captureId", "capturedAt", "device", "colorScheme", "fileUrl")}
        return record

    def _marks(self, page, blocked, device, args):
        """Paul's marks found again in this render, each at the viewport he marked it in: the element (by the selector
        he hit with the same words, else at the same page spot), its place now, and a screenshot of that view. One that
        cannot be drawn is None, and the others go on."""
        from .view_marks import page_area, page_point
        folder = Path(str(args.get("folder") or ""))
        if not folder.is_dir():
            raise ValueError("No folder for the marks' pictures")
        spec = DEVICES[device]
        results = []
        try:
            for mark in args.get("marks") or []:
                try:
                    page.set_viewport_size({"width": mark["viewport"]["w"], "height": mark["viewport"]["h"]})
                    element = mark.get("element") or {}
                    found = page.evaluate("spec => window.__nxPreviewDOM && window.__nxPreviewDOM.markAt ? window.__nxPreviewDOM.markAt(spec) : null",
                                          {"selector": element.get("selector") or "", "text": element.get("text") or "",
                                           "page": page_point(mark), "area": page_area(mark)})
                    if not found:
                        raise ValueError("The running page did not load its Preview bridge; its marks cannot be found")
                    page.wait_for_timeout(150)  # lazy images and sticky headers after the scroll
                    self._inside(page, blocked)
                    shot = folder / f"{mark['n']}-view.png"
                    page.screenshot(path=str(shot), type="png")
                except Exception:  # noqa: BLE001 - this mark goes without a picture
                    results.append(None)
                else:
                    results.append({"found": found, "screenshot": str(shot)})
        finally:
            page.set_viewport_size({"width": spec["width"], "height": spec["height"]})
        return {"ok": True, "previewId": self.preview.id, "device": device, "results": results}

    def _inside(self, page, blocked):
        if blocked or not _same_origin(page.url, self.preview.proxy_url):
            raise ValueError("The page tried to leave its bound preview. Reopen it before continuing")


def visual_call(preview, op, args, timeout=60):
    with preview.visual_lock:
        if preview.visual is None:
            preview.visual = _VisualWorkspace(preview)
    return preview.visual.request(op, args, timeout)


def capture_page(browser, url: str, device: str, path: Path) -> dict:
    spec = DEVICES[device]
    context, blocked = _bound_context(browser, url, viewport={"width": spec["width"], "height": spec["height"]},
                                  device_scale_factor=spec["scale"], is_mobile=spec["mobile"], has_touch=spec["mobile"])
    try:
        page = context.new_page()
        started = time.monotonic()
        status = "ok"
        detail = ""
        try:
            response = page.goto(url, wait_until="load", timeout=20000)
            if response is not None and response.status >= 400:
                status, detail = "server-error", f"HTTP {response.status}"
            try:
                page.wait_for_load_state("networkidle", timeout=4000)
            except Exception:  # noqa: BLE001 - a page that keeps a socket open is still captured
                pass
            ready = _settle_page(page)
            if blocked or not _same_origin(page.url, url):
                return {"device": device, "status": "outside-preview", "detail": "The page tried to leave the bound preview; no project capture accepted.", "capturedAt": _now()}
            overlay = page.evaluate("""() => { const o = document.querySelector('vite-error-overlay');
              if (!o) return null; const r = o.shadowRoot; const t = s => (r && r.querySelector(s)?.textContent || '').trim();
              return {message: t('.message-body') || t('.message') || 'Build error', file: t('.file')}; }""")
            if overlay:
                status, detail = "build-error", (overlay.get("file") + " " + overlay.get("message", "")).strip()[:400]
            title = page.title()
        except Exception as error:  # noqa: BLE001 - the dev server is down or the page never loaded
            return {"device": device, "status": "outside-preview" if blocked else "unreachable",
                    "detail": "The page tried to leave the bound preview; no project capture accepted." if blocked else str(error).splitlines()[0][:300], "capturedAt": _now()}
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), type="png")
        if blocked or not _same_origin(page.url, url):
            return {"device": device, "status": "outside-preview", "detail": "The page left the bound preview during capture; no project capture accepted.", "capturedAt": _now()}
        pixels = path.read_bytes()
        if status == "ok" and _blank(path):
            status, detail = "blank", "The page rendered an empty frame"
        return {"device": device, "status": status, "detail": detail, "file": path.name, "sha256": hashlib.sha256(pixels).hexdigest(),
                "bytes": len(pixels), "width": spec["width"], "height": spec["height"], "title": title,
                "capturedAt": _now(), "readiness": ready, "observationKind": "rendered-dom",
                "ms": round((time.monotonic() - started) * 1000)}
    finally:
        context.close()


def pair_change(before: dict | None, after: dict, previous_id: str | None) -> dict:
    """A change record. The before side is used only if it is the capture of exactly the previous source identity and
    every device frame on it is a real page; otherwise it is recorded missing with the reason."""
    reason = ""
    if before is None:
        reason = ("There is no capture of the version before this change (the preview was not open, or the change came "
                  "before the first capture finished).")
    elif before.get("identity") != previous_id:
        reason = "The only earlier capture is of a different version, so it is not shown as the before."
        before = None
    else:
        bad = [shot for shot in before.get("shots", {}).values() if shot.get("status") != "ok"]
        if bad:
            reason = f"The previous version could not be captured as a page ({bad[0]['status']}: {bad[0].get('detail') or 'no frame'})."
            before = None
    after_ok = [device for device, shot in after.get("shots", {}).items() if shot.get("status") == "ok"]
    return {"before": before, "after": after, "beforeMissing": reason or None,
            "comparable": [device for device in after_ok if before and before["shots"].get(device, {}).get("status") == "ok"]}


class _Watcher:
    def __init__(self, preview: Preview):
        self.preview = preview
        self.folder = _project_dir(preview.root, preview.project)
        self.stopping = threading.Event()
        self.status = "starting"
        self.detail = ""
        self.chrome_pid = None
        self.thread = threading.Thread(target=self._run, name=f"preview-captures-{preview.id}", daemon=True)
        self.thread.start()

    def view(self) -> dict:
        return {"status": self.status, "detail": self.detail, "chromePid": self.chrome_pid}

    def stop(self):
        self.stopping.set()
        self.thread.join(timeout=15)

    def _index(self) -> dict:
        return _captures(self.preview.root, self.folder, read_saved)

    def _save(self, index: dict):
        index["changes"] = index["changes"][-60:]
        atomic_write_json(self.folder / "captures.json", index)

    def _capture(self, chrome: _Chrome, identity: dict) -> dict:
        # Refuse before launching Chrome, then authorize each real connection through the proxy as it is made.
        if not self.preview.owned():
            raise RuntimeError("the program answering on the preview's address is not the chat's dev server (or unknown)")
        self.status, self.detail = "capturing", identity["id"]
        browser = chrome.get()
        self.chrome_pid = chrome.pid()
        shots = {}
        for device in DEVICES:
            shots[device] = capture_page(browser, self.preview.proxy_url, device,
                                         self.folder / "captures" / f"{identity['id']}-{device}.png")
        return {"identity": identity["id"], "files": identity["files"], "capturedAt": _now(), "shots": shots,
                "upstream": self.preview.upstream}

    def _run(self):
        chrome = _Chrome()
        signature, moved_at, settled = None, 0.0, None
        try:
            while not self.stopping.wait(1.0):
                try:
                    now_signature = stat_signature(self.preview.project)
                    if now_signature != signature:
                        signature, moved_at, settled = now_signature, time.time(), None
                        self.status, self.detail = "watching", "source changing"
                        continue
                    if settled == signature or time.time() - moved_at < SETTLE_S:
                        chrome.close_if_idle(IDLE_BROWSER_S)
                        self.chrome_pid = chrome.pid()
                        continue
                    identity = source_identity(self.preview.project)
                    index = self._index()
                    previous = index.get("lastIdentity")
                    if identity["id"] not in index["captures"]:
                        index["captures"][identity["id"]] = self._capture(chrome, identity)
                    if previous and previous != identity["id"]:
                        before = index["captures"].get(previous)
                        after = index["captures"][identity["id"]]
                        record = pair_change(before, after, previous)
                        record.update(id="chg-" + secrets.token_hex(5), at=_now(), fromIdentity=previous, toIdentity=identity["id"],
                                      files=changed_files({"files": (before or {}).get("files") or index.get("lastFiles") or {}}, identity),
                                      sessionId=self.preview.session_id)
                        index["changes"].append(record)
                    index["lastIdentity"], index["lastFiles"] = identity["id"], identity["files"]
                    self._save(index)
                    settled = signature
                    self.status, self.detail = "watching", f"captured {identity['id']}"
                except Exception as error:  # noqa: BLE001 - a failed round is reported and retried on the next change
                    self.status, self.detail = "error", (str(error).strip() or type(error).__name__).splitlines()[0][:300]
                    settled = signature
        finally:
            chrome.close()
            self.chrome_pid = None
            self.status = "stopped"


# ---- clips (idea 57) ---------------------------------------------------------------------------------------------

STEP_KINDS = {"click", "type", "key", "wait", "scroll", "goto"}


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _clean_steps(steps) -> list[dict]:
    if not isinstance(steps, list) or not 1 <= len(steps) <= 40:
        raise ValueError("A clip needs 1 to 40 steps")
    clean = []
    for step in steps:
        if not isinstance(step, dict) or step.get("kind") not in STEP_KINDS:
            raise ValueError("Each step is click, type, key, wait, scroll or goto")
        item = {"kind": step["kind"]}
        for field in ("selector", "text", "key", "url"):
            if isinstance(step.get(field), str) and step[field]:
                item[field] = step[field][:500]
        try:
            item["ms"] = max(0, min(5000, int(step.get("ms", 600))))
        except (TypeError, ValueError):
            item["ms"] = 600
        if step["kind"] in {"click", "type"} and not item.get("selector"):
            raise ValueError("Click and type steps need the element's selector")
        clean.append(item)
    return clean


def record_clip(root: Path, args: dict, preview: "Preview") -> dict:
    """Run a real interaction with the open preview's dev server in a hidden browser that films it, convert the film to an
    mp4 without audio where ffmpeg is there, keep a receipt."""
    if not enabled()["clips"]:
        return {"ok": False, "status": "off", "error": "Demo clips are switched off (NEYVIA_DEMO_CLIPS=0)"}
    if not preview.owned():
        raise ValueError(preview.refusal())
    port, path = preview.port, preview.path
    url = f"http://{preview.upstream_host}{path}"
    capture_url = preview.proxy_url  # every actual connection uses the same owned, credential-filtering proxy
    proxy = urlsplit(capture_url)
    steps = _clean_steps(args.get("steps"))
    device = args.get("device") if args.get("device") in DEVICES else "desktop"
    spec = DEVICES[device]
    project = preview.project
    folder = _store(root) / "clips"
    folder.mkdir(parents=True, exist_ok=True)
    clip_id = "clip-" + time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    raw_dir = folder / (clip_id + "-raw")
    from .installed_browser import installed_playwright
    began = time.monotonic()
    done = []
    poster = folder / (clip_id + ".png")
    with installed_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--disable-gpu"])
        try:
            context, blocked = _bound_context(browser, capture_url, viewport={"width": spec["width"], "height": spec["height"]},
                                          device_scale_factor=1, is_mobile=spec["mobile"], has_touch=spec["mobile"],
                                          record_video_dir=str(raw_dir), record_video_size={"width": spec["width"], "height": spec["height"]})
            page = context.new_page()
            response = page.goto(capture_url, wait_until="load", timeout=20000)
            if response is not None and response.status >= 500:
                raise ValueError("The bound project preview is not answering; no demo clip accepted.")
            page.wait_for_timeout(500)
            for step in steps:
                if blocked or not _same_origin(page.url, capture_url):
                    raise ValueError("The page tried to leave the bound preview; no demo clip accepted.")
                if time.monotonic() - began > 60:
                    raise ValueError("A clip is at most 60 seconds")
                kind = step["kind"]
                if kind == "click":
                    page.click(step["selector"], timeout=5000)
                elif kind == "type":
                    page.fill(step["selector"], step.get("text", ""), timeout=5000)
                elif kind == "key":
                    page.keyboard.press(step.get("key") or "Enter")
                elif kind == "scroll":
                    page.mouse.wheel(0, int(step.get("text") or 400))
                elif kind == "goto":
                    host2, port2, path2 = _loopback_url(step.get("url"))
                    if host2 not in preview.addresses or port2 != port:
                        raise ValueError("A clip stays on the previewed dev server")
                    response = page.goto(f"{proxy.scheme}://{proxy.netloc}{path2}", wait_until="load", timeout=20000)
                    if response is not None and response.status >= 500:
                        raise ValueError("The bound project preview is not answering; no demo clip accepted.")
                page.wait_for_timeout(step["ms"])
                done.append(step)
            page.wait_for_timeout(400)
            if blocked or not _same_origin(page.url, capture_url):
                raise ValueError("The page tried to leave the bound preview; no demo clip accepted.")
            video = page.video
            context.close()
            webm = Path(video.path())
            video.last_frame(poster)
        except Exception as error:
            if blocked and not isinstance(error, ValueError):  # the stopped page load, in words the person can use
                raise ValueError("The page tried to leave the bound preview; no demo clip accepted.") from error
            raise
        finally:
            browser.close()
    seconds = round(time.monotonic() - began, 2)
    mp4 = folder / (clip_id + ".mp4")
    ffmpeg = _ffmpeg()
    if ffmpeg:
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(webm), "-an", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", str(mp4)], check=True, timeout=120, stdin=subprocess.DEVNULL)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-sseof", "-0.6", "-i", str(mp4), "-frames:v", "1", str(poster)],
                       check=True, timeout=60, stdin=subprocess.DEVNULL)
        shutil.rmtree(raw_dir, ignore_errors=True)
        media = mp4
    else:
        media = folder / (clip_id + ".webm")
        webm.replace(media)
        shutil.rmtree(raw_dir, ignore_errors=True)
    data = media.read_bytes()
    blank = poster.exists() and _blank(poster)
    receipt = {"schema": "neyvia.demo-clip.v1", "id": clip_id, "label": str(args.get("label") or "")[:200],
               "featureId": str(args.get("featureId") or "")[:40], "url": url, "device": device, "steps": done,
               "stepsAsked": len(steps), "recordedAt": _now(), "seconds": seconds, "file": media.name,
               "poster": poster.name if poster.exists() else None, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
               "audio": False, "posterBlank": blank, "engine": "this computer's own browser, hidden",
               "build": {"project": str(project) if project else None, "sessionId": preview.session_id,
                         "identity": source_identity(project)["id"] if project else None,
                         "evidence": str(args.get("evidence") or "")[:500] or None}}
    atomic_write_json(folder / (clip_id + ".json"), receipt)
    return {"ok": True, "clip": receipt}


def list_clips(root: Path, feature: str = "") -> list[dict]:
    folder = _store(root) / "clips"
    rows = []
    for path in sorted(folder.glob("clip-*.json"), reverse=True) if folder.exists() else []:
        row = _read(path, None)
        if row and (not feature or row.get("featureId") == feature):
            row["present"] = (folder / row.get("file", "")).is_file()
            rows.append(row)
    return rows


def export_clip(root: Path, clip_id: str) -> dict:
    if not NAME.match(clip_id or ""):
        raise ValueError("Unknown clip")
    folder = _store(root) / "clips"
    receipt = _read(folder / f"{clip_id}.json", None)
    if not receipt or not (folder / receipt["file"]).is_file():
        raise ValueError("That clip's file is missing; record it again")
    target = Path(root) / "exports" / "clips"
    target.mkdir(parents=True, exist_ok=True)
    out = target / receipt["file"]
    shutil.copy2(folder / receipt["file"], out)
    atomic_write_json(target / f"{clip_id}.json", {**receipt, "exportedAt": _now()})
    copied = out.read_bytes()
    if hashlib.sha256(copied).hexdigest() != receipt["sha256"]:
        raise ValueError("The exported copy does not match the recorded clip")
    return {"ok": True, "path": str(out), "receipt": str(target / f"{clip_id}.json"), "sha256": receipt["sha256"]}


# ---- point and ask (idea 49) -------------------------------------------------------------------------------------

def _within(project: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(Path(project).resolve())
        return True
    except ValueError:
        return False


def _snippet(path: Path, line: int) -> list[dict]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not 1 <= line <= len(lines):
        return []
    return [{"line": number, "text": lines[number - 1][:240]} for number in range(max(1, line - 2), min(len(lines), line + 2) + 1)]


def locate(project: Path, element: dict) -> dict:
    """Where a picked element comes from. Exact only from the compiler's own JSX source; otherwise text matches."""
    if element.get("frame") == "cross-origin":
        return {"exact": False, "basis": "unsupported",
                "reason": "The element is inside an embedded page from another site; its source cannot be read from here."}
    raw = str(element.get("src") or "")
    if raw:
        match = re.match(r"^(.*):(\d+):(\d+)$", raw)
        if match:
            file_text, line, column = match.group(1), int(match.group(2)), int(match.group(3))
            from .caller_paths import on_other_server
            full = re.match(r"^[A-Za-z]:[\\/]|^/", file_text) and not on_other_server(file_text, lambda: (project, project.resolve()))
            candidate = Path(file_text) if full and Path(file_text).exists() else project / file_text.lstrip("\\/")
            if candidate.is_file() and _within(project, candidate) and not _linked(candidate) and candidate.stat().st_size <= MAX_FILE_BYTES:
                snippet = _snippet(candidate, line)
                if snippet:
                    own = element.get("srcFrom") == "self"
                    return {"exact": own, "basis": "compiler-jsx-source", "file": candidate.resolve().relative_to(project).as_posix(),
                            "line": line, "column": column, "snippet": snippet,
                            "scope": "element" if own else "nearest-tagged-ancestor",
                            "note": None if own else f"The picked element was made by a component; this is the closest element "
                                                     f"in your source that contains it (<{element.get('srcTag') or 'element'}>)."}
            return {"exact": False, "basis": "stale-source",
                    "reason": f"The page names {raw}, which is not a readable file in this project at that line (the page may be older than the files)."}
    # No compiler source: look for the element's own words or id in the project's files, and say it is a guess.
    needles = [text for text in (element.get("text"), element.get("id"), element.get("testId")) if isinstance(text, str) and 3 <= len(text.strip()) <= 80]
    # A container's words run across several tags ("Ridge loop, 11 km" + "Sat"): its first words, then the labels
    # inside a box Paul drew, are still where it lives.
    words = str(element.get("text") or "").split()
    needles += [" ".join(words[:count]) for count in range(min(len(words) - 1, 8), 1, -1) if len(" ".join(words[:count])) >= 6]
    needles += [label for label in element.get("covered") or [] if isinstance(label, str) and 3 <= len(label) <= 80]
    candidates = []
    for needle in needles:
        needle = needle.strip()
        for path in _source_files(project):
            if path.suffix.lower() not in {".js", ".jsx", ".ts", ".tsx", ".html", ".vue", ".svelte", ".mdx"}:
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if needle in line:
                        candidates.append({"file": path.relative_to(Path(project).resolve()).as_posix(), "line": number, "text": line.strip()[:200], "matched": needle})
                        if len(candidates) >= 5:
                            break
            except OSError:
                continue
            if len(candidates) >= 5:
                break
        if candidates:
            break
    if candidates:
        return {"exact": False, "basis": "text-match", "candidates": candidates,
                "reason": "This page carries no compiler source, so these are places where the element's words appear: likely, not exact."}
    return {"exact": False, "basis": "none",
            "reason": "This page carries no compiler source and the element's words were not found in the project's files."}


def ask_text(project: Path, element: dict, request: str, located: dict, feel: dict) -> str:
    """The message sent to the same chat: the request, the element and where it comes from, and the feel to keep."""
    lines = [request.strip(), "", "The element I picked in the preview:"]
    if located.get("basis") == "compiler-jsx-source":
        where = f"{located['file']}:{located['line']}:{located['column']}"
        lines.append(f"- Source: {where} ({'exact, from the compiler' if located['exact'] else 'the closest tagged element that contains it, from the compiler'})")
    elif located.get("basis") == "text-match":
        lines.append("- Source: not known exactly. Likely places (text match): " + ", ".join(f"{row['file']}:{row['line']}" for row in located["candidates"][:3]))
    else:
        lines.append(f"- Source: unknown ({located.get('reason')})")
    lines.append(f"- Element: <{element.get('tag', '?')}>" + (f" text \"{str(element.get('text'))[:120]}\"" if element.get("text") else ""))
    if element.get("selector"):
        lines.append(f"- Selector: {str(element['selector'])[:200]}")
    if element.get("page"):
        lines.append(f"- Page: {str(element['page'])[:200]} at {element.get('viewport', '?')}")
    lines.append(f"- Project: {project}")
    note = feel_note(feel)
    if note:
        lines += ["", note]
    lines += ["", "Change only this element unless the request says otherwise; the preview reloads by itself and checks "
              "the element after your change, so there is no need to open a browser of your own for it."]
    return "\n".join(lines)


def picture(preview, args) -> dict:
    """The whole page as one picture at desktop or phone width, for marking where the live page cannot load (a phone
    over Tailscale reaches Neyvia, not this PC's loopback proxy)."""
    device = str(args.get("device") or "phone")
    record = visual_call(preview, "observe", {"device": device, "colorScheme": str(args.get("colorScheme") or "light"), "fullPage": True})
    return {"ok": True, "device": device, "fileUrl": record["fileUrl"], "viewport": record.get("viewport"),
            "capturedAt": record["capturedAt"], "captureId": record["captureId"]}


MARKS_DRAWN_S = 40   # the person waits for their notes to be sent; the pictures get no longer than this


def _draw_marks(preview, marks: list[dict], folder: Path, scheme: str) -> str:
    """Find each mark again in a fresh render and crop a picture of it. Says in plain words why some have none: the notes
    are sent all the same."""
    from .chromium_review import NoInstalledBrowser
    missing, end = "", time.monotonic() + MARKS_DRAWN_S
    for device in ("desktop", "phone"):
        group = [mark for mark in marks if (mark["device"] or "desktop") == device]
        if not group:
            continue
        try:
            rows = visual_call(preview, "marks", {"device": device, "colorScheme": scheme, "marks": group, "folder": str(folder)},
                               max(1.0, end - time.monotonic()))["results"]
        except NoInstalledBrowser as error:
            return str(error)
        except Exception:  # noqa: BLE001 - whatever stops the picture, the person's words go on
            rows = [None] * len(group)
        for mark, row in zip(group, rows):
            try:
                _draw_mark(mark, row, folder)
            except Exception:  # noqa: BLE001 - the same for one picture
                mark.pop("picture", None)
                missing = "The page could not be drawn again just now."
    return missing


def _draw_mark(mark: dict, row: dict, folder: Path) -> None:
    from . import view_marks
    found = row["found"]
    element = found.get("element")
    resolved = {"how": found.get("how") or "none", "viewport": found.get("viewport")}
    if element:
        resolved.update(element=view_marks.clean_element(element), scroll=found.get("scroll"))
    own_rect = (mark.get("element") or {}).get("rect")
    if resolved["how"] == "selector" and own_rect and element and element.get("rect"):
        moved = view_marks.follow(mark, own_rect, element["rect"])
    else:
        spot, area = view_marks.page_point(mark), view_marks.page_area(mark)
        scroll = found.get("scroll") or {"x": 0, "y": 0}
        moved = {"point": {"x": spot["x"] - scroll["x"], "y": spot["y"] - scroll["y"]}}
        if area:
            moved["area"] = {**area, "x": area["x"] - scroll["x"], "y": area["y"] - scroll["y"]}
    resolved["point"] = moved.get("point")
    if not mark["covered"] and found.get("covered"):
        mark["covered"] = [str(text)[:80] for text in found["covered"][:8]]
    picture = view_marks.crop(row["screenshot"], {**mark, **moved}, (element or {}).get("rect"),
                              folder / f"{mark['n']}.png", viewport_w=(found.get("viewport") or {}).get("w") or mark["viewport"]["w"])
    mark.update(resolved=resolved, picture=picture)
    Path(row["screenshot"]).unlink(missing_ok=True)


def send_marks(root: Path, preview, args) -> dict:
    """Paul's marks on this preview, made into the chat's message: each one found again in a fresh render at the
    width he marked it, cropped with his mark drawn on, located in the source, and described in plain words. Without
    a picture (no browser here, a page that does not load) the words, the element and its place are sent alone."""
    from . import view_marks
    marks = view_marks.clean_marks(args.get("marks"))
    batch = view_marks.new_batch(root, "preview", url=preview.upstream, chatId=preview.session_id, project=str(preview.project),
                                 previewId=preview.id)
    folder = Path(batch["folder"])
    missing = _draw_marks(preview, marks, folder, str(args.get("colorScheme") or "light"))
    for mark in marks:
        target = mark.get("element") or (mark.get("resolved") or {}).get("element")
        if target:
            mark["located"] = locate(preview.project, {**target, "covered": mark.get("covered") or []})
    batch["noPicture"] = missing
    batch["marks"] = marks
    batch["feel"] = feel_note(read_feel(root, preview.project)["feel"])
    batch = view_marks.save(batch)
    return {"ok": True, "batchId": batch["id"], "text": batch["text"], "resolved": batch["resolved"], "pictures": batch["pictures"],
            "noPicture": missing or None, "marks": batch["marks"], "signature": stat_signature(preview.project)}


# ---- the registry and the calls ----------------------------------------------------------------------------------

_PREVIEWS: dict[str, Preview] = {}
_LOCK = threading.Lock()


def _reap():
    for key, preview in list(_PREVIEWS.items()):
        if time.time() - preview.touched > IDLE_PREVIEW_S or not preview.live_holds():
            _PREVIEWS.pop(key, None)
            preview.close()


def close_all() -> int:
    """Stop every preview proxy and watcher (service shutdown, contract cleanup)."""
    with _LOCK:
        rows = list(_PREVIEWS.items())
        for key, preview in rows:
            _PREVIEWS.pop(key, None)
            preview.close()
    return len(rows)


def _find(args: dict) -> Preview:
    preview = next((row for row in _PREVIEWS.values() if row.id == args.get("id")), None)
    if preview is None:
        raise ValueError("That preview is closed; open it again")
    preview.touched = time.time()
    return preview


def call(root, op: str, args: dict, *, binding: ChatBinding | None = None, origin: str | None = None) -> dict:
    """One preview operation. `binding` answers for the chat (folder, own output, Neyvia's ports); `origin` is the
    asking page's origin from the request, the only one the bridge will talk to."""
    root = Path(root)
    switches = enabled()
    if op == "open":
        if not switches["preview"]:
            return {"ok": True, "off": True, "switches": switches}
        # Checked before taking the registry lock: reading the chat's output can take a moment.
        session_id, project = _chat_folder(binding, args)
        _host, port, _path = _loopback_url(args.get("url"))
        basis, owner = _chat_server(binding, session_id, project, port)
        hosts = _origins(origin)
        with _LOCK:
            _reap()
            key = f"{root.resolve()}|{session_id}|{project_key(project)}|{args['url']}"
            preview = _PREVIEWS.get(key)
            if preview is None:
                preview = _PREVIEWS[key] = Preview(root, project, args["url"], session_id, basis, hosts, owner)
            preview.hosts |= hosts
            preview.touched = time.time()
            hold = "hold-" + secrets.token_hex(6)
            preview.holders[hold] = time.time()
            return {"ok": True, "preview": preview.view(), "hold": hold, "feel": read_feel(root, project), "switches": switches}
    with _LOCK:
        _reap()
        if op == "status":
            return {"ok": True, "switches": switches, "open": [row.view() for row in _PREVIEWS.values()]}
        if op == "clips":
            return {"ok": True, "clips": list_clips(root, str(args.get("featureId") or "")), "switches": switches}
        if op == "clip.export":
            pass
        else:
            # Everything else names the open preview: its chat, project and address were bound when it opened.
            preview = _find(args)
            if preview.root.resolve() != root.resolve():
                raise ValueError("That preview belongs to another workspace")
            project = preview.project
            if op == "ping":
                if str(args.get("hold") or "") in preview.holders:
                    preview.holders[str(args["hold"])] = time.time()
                return {"ok": True, "preview": preview.view()}
            if op == "close":
                # Each view releases only its own hold; the proxy stops when no view holds it (or after IDLE_PREVIEW_S).
                preview.holders.pop(str(args.get("hold") or ""), None)
                if preview.live_holds():
                    return {"ok": True, "closed": None, "stillOpenFor": len(preview.holders)}
                for key, row in list(_PREVIEWS.items()):
                    if row is preview:
                        _PREVIEWS.pop(key)
                preview.close()
                return {"ok": True, "closed": preview.id}
            if op == "feel.get":
                current = read_feel(root, project)
                return {"ok": True, **current, "note": feel_note(current["feel"])}
            if op == "feel.set":
                saved = write_feel(root, project, args.get("feel") or {})
                return {"ok": True, **saved, "note": feel_note(saved["feel"])}
            if op == "feel.reset":
                # Reset is reversible: the choice it replaced is kept as `previous` until the next reset.
                saved = write_feel(root, project, DEFAULT_FEEL, keep_previous=True)
                return {"ok": True, **saved, "note": ""}
            if op == "feel.restore":
                current = read_feel(root, project)
                if not current.get("previous"):
                    raise ValueError("There is no earlier feel to bring back")
                saved = write_feel(root, project, current["previous"])
                return {"ok": True, **saved, "note": feel_note(saved["feel"])}
            if op == "locate":
                return {"ok": True, "located": locate(project, args.get("element") or {})}
            if op == "ask":
                element = args.get("element") or {}
                request = str(args.get("request") or "").strip()
                if not request:
                    raise ValueError("Say what should change")
                located = locate(project, element)
                feel = read_feel(root, project)["feel"]
                # The source as it is now: the chat's change is when these files change (see op "source").
                return {"ok": True, "located": located, "text": ask_text(project, element, request, located, feel),
                        "signature": stat_signature(project)}
            if op == "source":
                return {"ok": True, "signature": stat_signature(project)}
            if op == "model.latest":
                return {"ok": True, "frame": preview.visual.latest if preview.visual else None}
            if op == "changes":
                index = _captures(root, _project_dir(root, project))
                return {"ok": True, "projectKey": project_key(project), "changes": list(reversed(index["changes"])),
                        "current": index.get("lastIdentity"), "captureCount": len(index["captures"]), "switches": switches,
                        # Why this version has no picture, in words for the person; nothing while all is well.
                        "problem": preview.watcher.detail if preview.watcher and preview.watcher.status == "error" else None}
            if op not in {"clip.record", "model.observe", "model.capture", "model.click", "model.type", "model.image", "model.reload",
                          "marks.send", "frame"}:
                raise ValueError(f"Unknown preview operation: {op}")
    if op in {"marks.send", "frame"}:
        # A render and a crop per mark: seconds, so outside the registry lock.
        if preview.root.resolve() != root.resolve():
            raise ValueError("That preview belongs to another workspace")
        return send_marks(root, preview, args) if op == "marks.send" else picture(preview, args)
    if op.startswith("model."):
        if preview.root.resolve() != root.resolve():
            raise ValueError("That preview belongs to another workspace")
        return visual_call(preview, op.removeprefix("model."), args)
    # Recording and exporting run outside the registry lock: they take seconds.
    if op == "clip.record":
        return record_clip(root, args, preview)
    return export_clip(root, str(args.get("clip") or args.get("id") or ""))


def _registered_file(root: Path, kind: str, key: str, name: str) -> Path | None:
    """The capture or clip file only when this service's own index or receipt names it; resolved inside its store."""
    base = _store(root).resolve()
    if not NAME.match(name or ""):
        return None
    if kind == "capture":
        if not re.fullmatch(r"[0-9a-f]{16}", key or ""):
            return None
        folder = base / key
        meta = _read(folder / "project.json", None)
        index = _read(folder / "captures.json", None)
        if not meta or meta.get("key") != key or not index:
            return None
        named = {shot.get("file") for capture in (index.get("captures") or {}).values()
                 for shot in (capture.get("shots") or {}).values() if isinstance(shot, dict)}
        path = folder / "captures" / name
    elif kind == "frame":
        if not re.fullmatch(r"[0-9a-f]{16}", key or "") or not re.fullmatch(r"frame-[0-9a-f]{16}\.png", name or ""):
            return None
        folder = base / key / "frames"
        receipt = _read(folder / Path(name).with_suffix(".json"), {})
        path = folder / name
        named = {Path(receipt.get("screenshot") or "").name} if receipt.get("rendered") else set()
    elif kind == "clip":
        folder = base / "clips"
        named = set()
        for receipt_path in folder.glob("clip-*.json") if folder.is_dir() else []:
            receipt = _read(receipt_path, None) or {}
            if receipt.get("schema") == "neyvia.demo-clip.v1":
                named |= {receipt.get("file"), receipt.get("poster")}
        path = folder / name
    else:
        return None
    if name not in named:
        return None
    path = path.resolve()
    return path if path.is_file() and _within(base, path) else None


def serve_file(root, handler, parsed) -> None:
    """GET /api/ui/preview/file?kind=capture|clip&project=<key>&name=<file>: a capture or clip this service made."""
    from urllib.parse import parse_qs
    query = parse_qs(parsed.query)
    kind = (query.get("kind") or [""])[0]
    name = (query.get("name") or [""])[0]
    key = (query.get("project") or [""])[0]
    path = _registered_file(Path(root), kind, key, name)
    if path is None:
        handler.send_response(404)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    data = path.read_bytes()
    mime = {".png": "image/png", ".mp4": "video/mp4", ".webm": "video/webm", ".json": "application/json"}.get(path.suffix, "application/octet-stream")
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Cache-Control", "private, max-age=31536000, immutable")
    # The desktop shell (tauri.localhost) shows these pictures cross-origin: the same CORS answer as the API (its
    # own origin and the desktop shell only), and a resource policy that lets its pages embed them.
    from .web_backend import _send_cors_headers
    _send_cors_headers(handler)
    handler.send_header("Cross-Origin-Resource-Policy", "cross-origin")
    if (query.get("download") or [""])[0] == "1":
        handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
