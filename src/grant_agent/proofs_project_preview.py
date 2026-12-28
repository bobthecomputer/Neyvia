"""Project preview contracts (plan 41, preview lane: ideas 48, 49, 50, 51, 55, 57).

Offline: a tiny loopback page server, started by PID inside a temporary project folder, stands in for a chat's dev
server; a stand-in binding answers for the chat (its folder and command output); the preview's pure display rules run
under node. No chat, model, browser or Neyvia service is started; before/after captures are switched off for the run
(their pairing rules are checked directly).
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from .proofs_a_sessions import require

REPO = Path(__file__).resolve().parents[2]
MODEL = REPO / "web/src/neyvia/next/nxProjectPreviewModel.js"
RUNTIME = "var require_jsx_dev_runtime = () => ({ jsxDEV() { return null; }, Fragment: 1 });\nexport default require_jsx_dev_runtime();\n"
PAGE = "<!doctype html><html><head><title>Fixture</title></head><body><div id=\"root\">Plants that arrive happy</div></body></html>"
HOST = "http://127.0.0.1:48416"
FIXTURE = r"""
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
PAGE, RUNTIME = json.loads(sys.argv[1])

class Page(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            seen = "cookie=%s auth=%s" % ("yes" if self.headers.get("Cookie") else "none", "yes" if self.headers.get("Authorization") else "none")
            if self.path == "/ws":
                head = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSet-Cookie: wssession=1; Path=/\r\n"
                self.wfile.write((head + "X-Seen: " + seen + "\r\n\r\nhello").encode())
            else:
                self.wfile.write(("HTTP/1.1 403 Forbidden\r\nSet-Cookie: wsrefused=1; Path=/\r\nX-Seen: " + seen + "\r\nContent-Length: 0\r\n\r\n").encode())
            self.wfile.flush()
            self.close_connection = True
            return
        if self.path in ("/", "/plain"):
            body, kind = PAGE.encode(), "text/html; charset=utf-8"
        elif self.path.startswith("/node_modules/.vite/deps/react_jsx-dev-runtime.js"):
            body, kind = RUNTIME.encode(), "text/javascript"
        elif self.path == "/echo":
            body = json.dumps({"cookie": self.headers.get("Cookie"), "authorization": self.headers.get("Authorization")}).encode()
            kind = "application/json"
        else:
            self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Set-Cookie", "devsession=1; Path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
print(server.server_address[1], flush=True)
server.serve_forever()
"""


@contextmanager
def _dev_server(folder: Path):
    """A stand-in dev server started in the project folder, as a chat's `npm run dev` would be; stopped by its own handle."""
    process = subprocess.Popen([sys.executable, "-c", FIXTURE, json.dumps([PAGE, RUNTIME])], cwd=folder, stdout=subprocess.PIPE,
                               stdin=subprocess.DEVNULL, text=True)
    try:
        port = int(process.stdout.readline().strip())
        yield process, f"http://127.0.0.1:{port}/"
    finally:
        process.kill()
        process.wait(timeout=10)
        process.stdout.close()


@contextmanager
def _env(**values):
    saved = {name: os.environ.get(name) for name in values}
    os.environ.update({name: value for name, value in values.items()})
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _get(url: str, headers: dict | None = None) -> tuple[int, dict, str]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=10) as response:
            return response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read().decode()


def _handshake(proxy_url: str, path: str) -> str:
    """A live-reload websocket handshake through the proxy, carrying the owner's cookie and sign-in; the raw answer."""
    host, port = proxy_url.split("//", 1)[1].split("/", 1)[0].split(":")
    with socket.create_connection((host, int(port)), timeout=10) as sock:
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n"
                      "Cookie: neyvia_session=owner\r\nAuthorization: Bearer owner\r\n\r\n").encode())
        answer = b""
        try:
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                answer += chunk
        except OSError:
            pass
    return answer.decode("latin-1")


def _project(folder: Path) -> Path:
    project = folder / "shop"
    (project / "src").mkdir(parents=True)
    (project / "src/App.jsx").write_text("export default function App() {\n  return (\n    <main>\n      <button className=\"cta\">Start your subscription</button>\n    </main>\n  );\n}\n", encoding="utf-8")
    (project / "src/styles.css").write_text(".cta { color: green; }\n", encoding="utf-8")
    return project


def _refused(call) -> str:
    try:
        call()
    except ValueError as error:
        return str(error)
    return ""


def _proxy_procedure(root: Path, project: Path, url: str, binding) -> dict:
    """The proxy shows the real page with the bridge added, tags the compiler's JSX source, reuses one proxy per chat,
    project and address, opens only on the chat's own folder for a dev server whose listening process runs there,
    stops forwarding when another program takes the port, never passes the owner's credentials on and talks to one
    exact origin."""
    from . import project_preview as pp
    contract = "preview.proxy.bridge-and-bounds"
    opened = lambda **args: pp.call(root, "open", {"url": url, "sessionId": "chat-1", **args}, binding=binding, origin=HOST)  # noqa: E731
    try:
        held = opened()
        second = opened()
        first, again = held["preview"], second["preview"]
        require(first["id"] == again["id"] and len(pp.call(root, "status", {})["open"]) == 1, contract,
                "opening the same chat, project and address again must reuse its one proxy, never start another")
        released = pp.call(root, "close", {"id": first["id"], "hold": second["hold"]})
        require(released["closed"] is None and _get(first["proxyUrl"])[0] == 200 and pp.call(root, "ping", {"id": first["id"]})["preview"]["views"] == 1, contract,
                "one view closing (another window, a remounted pane) leaves the preview open for the view still showing it")
        first["hold"] = held["hold"]
        gone = opened()
        pp._find({"id": first["id"]}).holders[gone["hold"]] -= pp.HOLD_TTL_S + 1   # that window closed without saying so
        require(pp.call(root, "ping", {"id": first["id"], "hold": held["hold"]})["preview"]["views"] == 1, contract,
                "a view that stopped pinging (closed or crashed window) lets go of the preview on its own")
        require(Path(first["project"]) == project.resolve() and first["basis"] == "listening process runs in this chat's folder", contract,
                "the project is the chat's own folder and the dev server is bound to it by its listening process")
        status, headers, html = _get(first["proxyUrl"])
        require(status == 200 and "/__nx_preview/bridge.js?k=" + first["key"] in html and "Plants that arrive happy" in html, contract,
                "an HTML page must arrive whole, with the bridge script added")
        require(not any(name.lower() in {"x-frame-options", "set-cookie"} for name in headers), contract,
                "the loopback copy drops frame refusals so it can show beside the chat, and never sets a cookie on 127.0.0.1")
        _status, _headers, echo = _get(first["proxyUrl"].rstrip("/") + "/echo", {"Cookie": "neyvia_session=owner", "Authorization": "Bearer owner"})
        require(json.loads(echo) == {"cookie": None, "authorization": None}, contract, "the owner's cookie and authorization never reach the dev server")
        _status, _headers, runtime = _get(first["proxyUrl"].rstrip("/") + "/node_modules/.vite/deps/react_jsx-dev-runtime.js?v=1")
        require("__nxRuntime" in runtime and "data-nx-src" in runtime and runtime.rstrip().endswith("export default __nxRuntime;"), contract,
                "the pre-bundled JSX dev runtime must add the compiler's source to host elements")
        require(pp.call(root, "status", {})["open"][0]["sourceTags"] == "jsx-dev-source", contract, "the preview must say its source tags are on")
        _status, _headers, bridge = _get(first["proxyUrl"].rstrip("/") + "/__nx_preview/bridge.js?k=x")
        config = json.loads(bridge.split("window.__NX_PREVIEW__=", 1)[1].split(";\n", 1)[0])
        require(config["key"] == first["key"] and config["hosts"] == [HOST] and 'postMessage(message, "*")' not in bridge
                and "hosts.indexOf(event.origin) < 0" in bridge, contract,
                "the bridge carries the preview's key and talks only to the asking page's origin")
        for bad in ("http://example.com:5173/", "https://127.0.0.1:5173/", "http://127.0.0.1:47881/", "http://127.0.0.1/"):
            require(_refused(lambda: opened(url=bad)), contract, f"{bad} must be refused: only a dev server on this PC is previewed")
        port = int(url.split(":")[2].strip("/"))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        refusals = {
            "no chat": _refused(lambda: pp.call(root, "open", {"url": url}, binding=binding)),
            "no binding": _refused(lambda: pp.call(root, "open", {"url": url, "sessionId": "chat-1"})),
            "unknown chat": _refused(lambda: opened(sessionId="chat-x")),
            "outside folder": _refused(lambda: opened(project=str(project.parent))),
            # chat-2's folder is elsewhere: even if its own command printed this address, it does not run there.
            "not this chat's server": _refused(lambda: opened(sessionId="chat-2")),
            "nothing listening": _refused(lambda: opened(url=f"http://127.0.0.1:{free}/")),
            "Neyvia port": _refused(lambda: pp.call(root, "open", {"url": url, "sessionId": "chat-1"},
                                                    binding=pp.ChatBinding(binding.folder_of, {port}))),
        }
        require(all(refusals.values()), contract, f"each of these must be refused: {[name for name, why in refusals.items() if not why]}")
        require("runs somewhere else" in refusals["not this chat's server"] and first["owner"]["pid"] and first["owner"]["created"], contract,
                "the preview is bound to the listening process (id and start time) in the chat's folder, never to an address the chat printed")
        opened_ws = _handshake(first["proxyUrl"], "/ws")
        refused_ws = _handshake(first["proxyUrl"], "/ws-refuse")
        require(opened_ws.startswith("HTTP/1.1 101") and "set-cookie" not in opened_ws.lower() and "X-Seen: cookie=none auth=none" in opened_ws
                and opened_ws.endswith("hello"), contract,
                "the live-reload websocket is tunnelled with the owner's cookie and sign-in stripped and the handshake's Set-Cookie dropped")
        require(refused_ws.startswith("HTTP/1.0 403") and "set-cookie" not in refused_ws.lower(), contract,
                "a refused websocket handshake keeps its status, never its cookie, and is not tunnelled")
        real_owner, real_listener = pp._connection_owner, pp._listener
        foreign = {"pid": 4, "created": 1.0, "cwd": str(project.parent), "cmdline": "some-other-server"}
        try:
            # Another program takes the port: the very next connection is refused, with no grace period.
            pp._connection_owner = lambda _sock: dict(foreign)
            taken, _headers, page = _get(first["proxyUrl"])
            taken_ws = _handshake(first["proxyUrl"], "/ws")
            error = pp.call(root, "ping", {"id": first["id"], "hold": held["hold"]})["preview"]["lastError"]
            # The system will not say who holds the other end: unknown authorizes nothing (page, websocket, captures).
            pp._connection_owner = lambda _sock: None
            unknown, _headers, unknown_page = _get(first["proxyUrl"])
            unknown_ws = _handshake(first["proxyUrl"], "/ws")
            unknown_error = pp.call(root, "ping", {"id": first["id"], "hold": held["hold"]})["preview"]["lastError"]
            pp._listener = lambda *_port: None
            capture_allowed = pp._find({"id": first["id"]}).owned()
        finally:
            pp._connection_owner, pp._listener = real_owner, real_listener
        require(taken == 502 and "different program" in page and taken_ws.startswith("HTTP/1.0 502") and error["kind"] == "foreign-listener", contract,
                "a program outside the project answering on the address is refused on its first connection, page and websocket; the page says so")
        require(unknown == 502 and "could not tell" in unknown_page and unknown_ws.startswith("HTTP/1.0 502") and unknown_error["kind"] == "unknown-listener"
                and capture_allowed is False, contract,
                "a program the system will not name is never forwarded to or captured")
        require(_get(first["proxyUrl"])[0] == 200, contract,
                "the chat's own dev server, named as the owner of the connection itself, is shown again at once")
        require(_refused(lambda: pp.call(root, "feel.get", {"project": str(project)})), contract,
                "operations after open name the open preview, never a folder from the request")
        with _env(NEYVIA_PREVIEW_SOURCE_TAGS="0"):
            plain_open = opened(url=url + "plain")
            plain = plain_open["preview"]
            _status, _headers, untouched = _get(plain["proxyUrl"].split("/plain")[0] + "/node_modules/.vite/deps/react_jsx-dev-runtime.js?v=1")
            require(untouched == RUNTIME and plain["sourceTags"] == "off", contract, "NEYVIA_PREVIEW_SOURCE_TAGS=0 must leave the runtime untouched")
            pp.call(root, "close", {"id": plain["id"], "hold": plain_open["hold"]})
        with _env(NEYVIA_PROJECT_PREVIEW="0"):
            require(opened().get("off") is True, contract, "NEYVIA_PROJECT_PREVIEW=0 must answer off so the chat shows the plain browser page")
        return {"first": first, "refusals": {name: why[:90] for name, why in refusals.items()}, "owner": first["owner"], "foreignPage": taken,
                "websocket": {"opened": opened_ws.split("\r\n")[0], "refused": refused_ws.split("\r\n")[0], "foreign": taken_ws.split("\r\n")[0],
                              "unknown": unknown_ws.split("\r\n")[0]}, "unknownPage": unknown}
    except Exception:
        pp.close_all()
        raise


def _down_procedure(root: Path, first: dict) -> dict:
    """With the dev server stopped the preview says so; closing it stops its proxy."""
    from . import project_preview as pp
    contract = "preview.proxy.bridge-and-bounds"
    try:
        down_status, _headers, down = _get(first["proxyUrl"])
        require(down_status == 502 and "data-nx-preview-down" in down and "/__nx_preview/bridge.js" in down, contract,
                "a stopped dev server must show an honest page the bridge reports, not a blank frame")
        port = int(first["proxyUrl"].split(":")[2].split("/")[0])
        pp.call(root, "close", {"id": first["id"], "hold": first["hold"]})
        with socket.socket() as probe:
            probe.settimeout(1)
            refused = probe.connect_ex(("127.0.0.1", port)) != 0
        require(refused and not pp.call(root, "status", {})["open"], contract, "closing the preview must stop its proxy")
        return {"downStatus": down_status, "closedPort": port}
    finally:
        pp.close_all()


def _files_procedure(root: Path, project: Path) -> dict:
    """Captures and clips are served only when this service's own capture index or clip receipt names them."""
    from . import project_preview as pp
    contract = "preview.proxy.bridge-and-bounds"
    folder = pp._project_dir(root, project)
    (folder / "captures").mkdir(exist_ok=True)
    (folder / "captures" / "aaaa-desktop.png").write_bytes(b"png")
    (folder / "captures" / "stray.png").write_bytes(b"not indexed")
    (folder / "captures.json").write_text(json.dumps({"captures": {"aaaa": {"shots": {"desktop": {"file": "aaaa-desktop.png"}}}}}), encoding="utf-8")
    key = pp.project_key(project)
    listed = pp._registered_file(root, "capture", key, "aaaa-desktop.png")
    stray = pp._registered_file(root, "capture", key, "stray.png")
    climb = pp._registered_file(root, "capture", key, "..")
    other = pp._registered_file(root, "capture", "0" * 16, "aaaa-desktop.png")
    clip = pp._registered_file(root, "clip", "", "clip-x.mp4")
    require(listed is not None and stray is None and climb is None and other is None and clip is None, contract,
            "a file is served only when its project's index or a clip receipt names it, inside the preview store")
    return {"served": listed.name, "refused": ["unindexed", "climb", "unknown project", "no receipt"]}


def _locate_procedure(project: Path) -> dict:
    """Exact only from the compiler's own tag on the element; everything else is labelled."""
    from .project_preview import ask_text, locate
    contract = "preview.point.honest-location"
    app = (project / "src/App.jsx").resolve()
    own = locate(project, {"src": f"{app.as_posix()}:4:7", "srcFrom": "self", "tag": "button", "text": "Start your subscription"})
    require(own["exact"] and own["file"] == "src/App.jsx" and own["line"] == 4 and any(row["line"] == 4 and "Start your" in row["text"] for row in own["snippet"]),
            contract, "an element tagged by the compiler must locate exactly, with the source lines around it")
    near = locate(project, {"src": f"{app.as_posix()}:3:5", "srcFrom": "ancestor", "srcTag": "main", "tag": "span"})
    require(not near["exact"] and near["scope"] == "nearest-tagged-ancestor" and near["note"], contract,
            "a component's element located through its closest tagged parent is not called exact")
    guess = locate(project, {"tag": "button", "text": "Start your subscription"})
    require(not guess["exact"] and guess["basis"] == "text-match" and guess["candidates"][0]["line"] == 4 and "not exact" in guess["reason"],
            contract, "without a compiler tag, a text match is offered as likely, never exact")
    stale = locate(project, {"src": f"{app.as_posix()}:400:1", "srcFrom": "self"})
    outside = locate(project, {"src": f"{Path(tempfile.gettempdir()).as_posix()}/elsewhere.jsx:1:1", "srcFrom": "self"})
    frame = locate(project, {"tag": "iframe", "frame": "cross-origin"})
    nothing = locate(project, {"tag": "div", "text": "Words that are nowhere"})
    require(stale["basis"] == "stale-source" and not stale["exact"] and outside["basis"] == "stale-source"
            and frame["basis"] == "unsupported" and nothing["basis"] == "none", contract,
            "a line past the file, a file outside the project, another site's frame and unknown words are said plainly")
    text = ask_text(project, {"tag": "button", "text": "Start your subscription", "selector": "main > button"}, "Make it say Start free", own,
                    {"density": "compact", "motion": 0, "contrast": "high"})
    require("src/App.jsx:4:7 (exact, from the compiler)" in text and "reduced motion" in text and text.startswith("Make it say Start free"), contract,
            "the request sent to the chat carries the exact location and the project's feel")
    linked = _linked_procedure(project)
    return {"exact": own["line"], "ancestor": near["scope"], "guess": guess["candidates"][0], "refusals": [stale["basis"], frame["basis"], nothing["basis"]],
            "linked": linked}


def _linked_procedure(project: Path) -> dict:
    """Files reached through a link are not the project's: a directory junction (and a file symlink where Windows
    allows one without extra rights) pointing outside the project is never hashed, searched or shown."""
    from .project_preview import locate, source_identity, stat_signature
    contract = "preview.point.honest-location"
    outside = project.parent / "outside-private"
    outside.mkdir(exist_ok=True)
    marker = "NX_OUTSIDE_ONLY_MARKER private line"
    (outside / "private.tsx").write_text(f"export const secret = '{marker}';\n", encoding="utf-8")
    junction, file_link = project / "src" / "linked", project / "src" / "linked-file.tsx"
    made = {"junction": False, "fileSymlink": False}
    try:
        if os.name == "nt":
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=30)
            made["junction"] = done.returncode == 0 and junction.is_dir()
        else:
            os.symlink(outside, junction, target_is_directory=True)
            made["junction"] = True
        try:
            os.symlink(outside / "private.tsx", file_link)
            made["fileSymlink"] = True
        except OSError as error:   # Windows without Developer Mode: file symlinks need rights this check does not take
            made["fileSymlinkRefused"] = str(error)[:120]
        require(made["junction"] and (junction / "private.tsx").read_text(encoding="utf-8").count(marker) == 1, contract,
                "the outside fixture must really be reachable through the junction for this check to mean anything")
        before_signature = stat_signature(project)
        files = source_identity(project)["files"]
        found = locate(project, {"tag": "span", "text": marker})
        exact = locate(project, {"src": f"{(junction / 'private.tsx').as_posix()}:1:1", "srcFrom": "self", "tag": "span"})
        relative = locate(project, {"src": "src/linked/private.tsx:1:1", "srcFrom": "self", "tag": "span"})
        via_file = locate(project, {"src": "src/linked-file.tsx:1:1", "srcFrom": "self", "tag": "span"}) if made["fileSymlink"] else None
        hashed_outside = any("linked" in name for name in files)
        shown_outside = marker in json.dumps([found, exact, relative, via_file])
        require(not hashed_outside and not shown_outside and found["basis"] == "none"
                and exact["basis"] == relative["basis"] == "stale-source" and (via_file is None or via_file["basis"] == "stale-source"), contract,
                "a file behind a junction or link pointing outside the project is never hashed, matched or shown")
        (outside / "private.tsx").write_text(f"export const secret = '{marker} changed';\n", encoding="utf-8")
        require(stat_signature(project) == before_signature, contract, "a change outside the project, seen through a link, is not a change to the project")
        return {**made, "hashedOutside": hashed_outside, "shownOutside": shown_outside, "textMatch": found["basis"], "exactThroughLink": exact["basis"]}
    finally:
        # Remove the links themselves first, never what they point at.
        if file_link.is_symlink():
            file_link.unlink()
        if os.path.lexists(junction):
            os.rmdir(junction) if os.name == "nt" else junction.unlink()


def _feel_procedure(root: Path, project: Path, preview_id: str) -> dict:
    from . import project_preview as pp
    contract = "preview.feel.kept-and-reversible"
    feel = lambda op, **args: pp.call(root, op, {"id": preview_id, **args})  # noqa: E731
    feel("feel.set", feel={"density": "compact", "motion": 0, "contrast": "high"})
    read = feel("feel.get")
    require(read["feel"] == {"density": "compact", "motion": 0, "contrast": "high"} and "reduced motion" in read["note"], contract,
            "a chosen feel must read back for the project after a reload, and its note must name reduced motion")
    other = pp.read_feel(root, project.parent)
    require(other["feel"] == pp.DEFAULT_FEEL, contract, "another project keeps its own (default) feel")
    reset = feel("feel.reset")
    require(reset["feel"] == pp.DEFAULT_FEEL and reset["previous"]["motion"] == 0, contract, "reset keeps the replaced choice so it can come back")
    back = feel("feel.restore")
    require(back["feel"]["density"] == "compact" and back["feel"]["motion"] == 0, contract, "Undo reset must bring the choice back")
    odd = feel("feel.set", feel={"density": "huge", "motion": 7, "contrast": "neon"})
    require(odd["feel"] == {"density": "comfortable", "motion": 2, "contrast": "normal"}, contract, "unknown values fall back to known steps")
    return {"note": read["note"], "restored": back["feel"]}


def _pairing_procedure(project: Path) -> dict:
    from .project_preview import changed_files, pair_change, source_identity
    contract = "preview.compare.matched-or-missing"
    first = source_identity(project)
    os.utime(project / "src/App.jsx", None)
    require(source_identity(project)["id"] == first["id"], contract, "touching a file without changing it is the same version")
    (project / "src/App.jsx").write_text((project / "src/App.jsx").read_text(encoding="utf-8").replace("Start your subscription", "Start free"), encoding="utf-8")
    second = source_identity(project)
    require(second["id"] != first["id"] and changed_files(first, second) == ["src/App.jsx"], contract, "an edit is a new version naming the changed file")
    ok = {"status": "ok", "file": "x.png", "capturedAt": 1}
    before = {"identity": first["id"], "shots": {"desktop": ok, "phone": ok}}
    after = {"identity": second["id"], "shots": {"desktop": ok, "phone": {"status": "blank", "detail": "empty frame"}}}
    matched = pair_change(before, after, first["id"])
    require(matched["beforeMissing"] is None and matched["comparable"] == ["desktop"], contract,
            "a pair is offered only where both sides are real frames (the blank phone after is not compared)")
    missing = pair_change(None, after, first["id"])
    wrong = pair_change({**before, "identity": "0" * 16}, after, first["id"])
    broken = pair_change({**before, "shots": {"desktop": {"status": "build-error", "detail": "App.jsx:4"}, "phone": ok}}, after, first["id"])
    require(missing["comparable"] == [] and missing["beforeMissing"] and wrong["before"] is None and wrong["comparable"] == []
            and broken["before"] is None and "build-error" in broken["beforeMissing"], contract,
            "no before, a before of another version and a build-error before are shown missing, never substituted")
    return {"from": first["id"], "to": second["id"], "matched": matched["comparable"], "missingReason": missing["beforeMissing"][:60]}


def _clips_procedure(folder: Path) -> dict:
    from .feature_clips import build
    contract = "clips.manifest.honest"
    clips = folder / "clips"
    clips.mkdir()
    real = clips / "clip-1.mp4"
    real.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 64)
    receipt = {"schema": "neyvia.demo-clip.v1", "id": "clip-1", "featureId": "48", "file": "clip-1.mp4", "sha256": hashlib.sha256(real.read_bytes()).hexdigest(),
               "steps": [{"kind": "click", "selector": ".cta"}], "posterBlank": False, "seconds": 3.2}
    (clips / "clip-1.json").write_text(json.dumps(receipt), encoding="utf-8")
    changed = clips / "clip-2.mp4"
    changed.write_bytes(b"different")
    (clips / "clip-2.json").write_text(json.dumps({**receipt, "id": "clip-2", "featureId": "49", "file": "clip-2.mp4"}), encoding="utf-8")
    (clips / "clip-3.json").write_text(json.dumps({**receipt, "id": "clip-3", "featureId": "50", "file": "gone.mp4"}), encoding="utf-8")
    (clips / "clip-4.mp4").write_bytes(b"orphan file without a receipt")
    tally = folder / "tally.md"
    tally.write_text("| 48 | Live preview | Queued |\n| 49 | Point and ask | Queued |\n| 50 | Before/after | Queued |\n| 51 | Phone | Queued |\n", encoding="utf-8")
    (folder / "handoff.md").write_text("## 51\nPhone and desktop receipts.\n", encoding="utf-8")
    manifest = build(tally, [clips], {"51": ["handoff.md#51 (lane handoff)"], "50": ["gone-handoff.md (never written)"]}, base=folder)
    states = {row["id"]: row["status"] for row in manifest["rows"]}
    require(states == {48: "clip", 49: "missing", 50: "missing", 51: "evidence-only"}, contract,
            "only a clip whose file hashes to its receipt counts; a changed or absent file is missing, evidence alone is labelled")
    rows = {row["id"]: row for row in manifest["rows"]}
    require(rows[51]["evidence"][0]["present"] and rows[51]["evidence"][0]["sha256"] and rows[50]["brokenEvidence"]
            and "do not resolve" in rows[50]["missing"], contract, "an evidence link counts only when its file exists now; a broken one is named")
    require(len(manifest["refusedReceipts"]) == 2 and all(row["missing"] for row in manifest["rows"] if row["status"] != "clip"), contract,
            "refused receipts are listed with why, and every row without a clip says what is missing")
    return {"counts": manifest["counts"], "refused": [row["why"] for row in manifest["refusedReceipts"]]}


def _model_procedure() -> dict:
    contract = "preview.point.honest-location"
    script = f"""
import(process.argv[1]).then(m => {{
  const exact = m.sourceLine({{ basis: "compiler-jsx-source", exact: true, file: "src/App.jsx", line: 4, column: 7 }});
  const near = m.sourceLine({{ basis: "compiler-jsx-source", exact: false, file: "src/App.jsx", line: 3, column: 5 }});
  const guess = m.sourceLine({{ basis: "text-match", candidates: [{{ file: "src/App.jsx", line: 4 }}], reason: "likely, not exact" }});
  const none = m.sourceLine({{ basis: "none", reason: "unknown" }});
  const diff = m.elementDiff({{ tag: "button", text: "Start your subscription", style: {{ color: "a" }}, rect: {{ w: 10, h: 10 }} }},
                             {{ tag: "button", text: "Start free", style: {{ color: "a" }}, rect: {{ w: 10, h: 10 }} }});
  const gone = m.elementDiff({{ tag: "button" }}, null);
  console.log(JSON.stringify({{ exact, near, guess, none, diff, gone,
    local: [m.isLocalDevServer("http://127.0.0.1:5173/"), m.isLocalDevServer("http://127.0.0.1:47881/"), m.isLocalDevServer("https://example.com/")] }}));
}});
"""
    out = subprocess.run(["node", "--input-type=module", "-e", script, MODEL.as_uri()], capture_output=True, text=True, timeout=60, check=True)
    seen = json.loads(out.stdout)
    require(seen["exact"]["tone"] == "exact" and seen["near"]["text"].startswith("Inside ") and seen["guess"]["tone"] == "guess"
            and seen["guess"]["text"].startswith("Likely") and "xact" not in seen["guess"]["text"] and seen["none"]["text"] == "Source not known",
            contract, "the card words a location exact only when the compiler tagged that element")
    require(seen["diff"]["changes"] == [{"what": "text", "from": "Start your subscription", "to": "Start free"}] and seen["gone"]["found"] is False
            and seen["local"] == [True, False, False], contract, "the after-change check names what changed, or that the element is gone")
    return {"exactTone": seen["exact"]["tone"], "guess": seen["guess"]["text"], "diff": seen["diff"]["changes"][0]}


def _navigation_bounds_procedure():
    from types import SimpleNamespace
    import inspect
    from . import project_preview as pp
    callbacks, sent, refused = [], [], []
    context = SimpleNamespace(route=lambda pattern, callback: callbacks.append(callback))
    browser = SimpleNamespace(new_context=lambda **options: context)
    _context, blocked = pp._bound_context(browser, 'http://127.0.0.1:5173/')
    for url, navigation, parent in [('http://127.0.0.1:5173/next',True,None),
                                    ('http://127.0.0.1:5199/private',True,None),
                                    ('https://example.invalid/',True,None),
                                    ('https://example.invalid/asset',False,None),
                                    ('https://example.invalid/frame',True,object())]:
        request = SimpleNamespace(url=url,is_navigation_request=lambda:navigation,frame=SimpleNamespace(parent_frame=parent))
        callbacks[0](SimpleNamespace(request=request,abort=lambda reason:refused.append(reason),continue_=lambda:sent.append(True)))
    require(len(sent)==3 and refused==['blockedbyclient','blockedbyclient'] and blocked==[True],
            'preview.proxy.bridge-and-bounds','a foreign top-level navigation is blocked before fetching; same-preview and embedded assets retain their paths')
    source = inspect.getsource(pp.record_clip)
    require('capture_url = preview.proxy_url' in source and 'page.goto(capture_url' in source and 'page.goto(url,' not in source
            and '_bound_context(browser, capture_url' in source and '_same_origin(page.url, capture_url)' in source,
            'preview.proxy.bridge-and-bounds','clips use the bound proxy and reject out-of-preview navigation, never a direct upstream bypass')
    require('_bound_context(browser, url' in inspect.getsource(pp.capture_page),
            'preview.proxy.bridge-and-bounds','before/after captures use the same navigation guard')
    require('capture_page(browser, self.preview.proxy_url' in inspect.getsource(pp._Watcher._capture),
            'preview.proxy.bridge-and-bounds','automatic captures also use the per-connection checked proxy')
    return {'requestGuard':'2 foreign top navigations refused before fetch; 3 allowed same-preview/resource/subframe paths',
            'clip':'owned proxy, no direct upstream bypass','boundary':'production route callback with controlled requests and source wiring; no browser journey claimed'}


def self_check(scratch=None) -> dict:
    from . import project_preview as pp
    cases = []
    with tempfile.TemporaryDirectory(prefix="project-preview-") as folder:
        base = Path(scratch or folder).resolve()
        base.mkdir(parents=True, exist_ok=True)
        root, project = base / "state", _project(base)
        other = base / "elsewhere"
        root.mkdir(exist_ok=True)
        other.mkdir(exist_ok=True)
        binding = pp.ChatBinding({"chat-1": str(project), "chat-2": str(other)}.get)
        with _env(NEYVIA_PREVIEW_CAPTURES="0", NEYVIA_UI_STATE_ROOT=str(root)):
            with _dev_server(project) as (_process, url):
                proxy = _proxy_procedure(root, project, url, binding)
                feel = _feel_procedure(root, project, proxy["first"]["id"])
            proxy["down"] = _down_procedure(root, proxy.pop("first"))
            cases.append({"id": "preview.proxy", "contracts": ["preview.proxy.bridge-and-bounds"], "ok": True, "observed": proxy})
            cases.append({"id": "preview.files", "contracts": ["preview.proxy.bridge-and-bounds"], "ok": True, "observed": _files_procedure(root, project)})
            cases.append({"id": "preview.navigation", "contracts": ["preview.proxy.bridge-and-bounds"], "ok": True, "observed": _navigation_bounds_procedure()})
            cases.append({"id": "preview.locate", "contracts": ["preview.point.honest-location"], "ok": True, "observed": _locate_procedure(project)})
            cases.append({"id": "preview.model", "contracts": ["preview.point.honest-location"], "ok": True, "observed": _model_procedure()})
            cases.append({"id": "preview.feel", "contracts": ["preview.feel.kept-and-reversible"], "ok": True, "observed": feel})
            cases.append({"id": "preview.pairing", "contracts": ["preview.compare.matched-or-missing"], "ok": True, "observed": _pairing_procedure(project)})
            cases.append({"id": "clips.manifest", "contracts": ["clips.manifest.honest"], "ok": True, "observed": _clips_procedure(base)})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "a stand-in dev server started in a temporary project folder and stopped by its own handle, a temporary state "
                        "folder, a stand-in chat binding and the preview model under node; no chat, model, browser or Neyvia service"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
