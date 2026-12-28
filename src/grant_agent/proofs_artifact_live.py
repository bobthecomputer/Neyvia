"""Artifact push contract: an open artifact pane hears a changed file from the PC instead of asking on a timer.

A real HTTP server on a proof port serves the real routes (neyvia_panes.stream_artifacts and serve_artifact)
for files in a scratch folder; a plain HTTP client reads the event stream as the pane's EventSource would.
Nothing live is read or changed.
"""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse

CONTRACTS = ("pane.artifact.push",)
PORT_ROLE = 48492


def require(value, message):
    if not value:
        raise ValueError(f"pane.artifact.push: {message}")


class _Stream:
    """The pane's side: frames as they arrive, each with the moment it arrived."""

    def __init__(self, port, paths):
        query = "&".join(f"path={quote(str(path))}" for path in paths)
        self.connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.connection.request("GET", f"/api/ui/panes/artifacts?{query}")
        self.response = self.connection.getresponse()
        self.frames, self.raw = [], []
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while True:
                line = self.response.fp.readline()
                if not line:
                    return
                with self.lock:
                    self.raw.append(line)
                    if line.startswith(b"data: "):
                        self.frames.append((time.monotonic(), json.loads(line[6:])))
        except (OSError, ValueError):
            return

    def wait(self, predicate, seconds=5.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            with self.lock:
                found = [frame for frame in self.frames if predicate(frame[1])]
            if found:
                return found[0]
            time.sleep(0.01)
        return None

    def since(self, at):
        with self.lock:
            return [frame for moment, frame in self.frames if moment >= at]

    def close(self):
        try:
            self.response.close()
            self.connection.close()
        except OSError:
            pass


def _server(root):
    from .neyvia_panes import serve_artifact, stream_artifacts

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/api/ui/panes/artifacts":
                stream_artifacts(root, self, parsed)
            else:
                serve_artifact(root, self, parsed)

        def log_message(self, *args):
            pass

    from .proof_ports import proof_port
    server = ThreadingHTTPServer(("127.0.0.1", proof_port(PORT_ROLE)), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def _get(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", path)
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response.status, body


def _push_procedure(root, port):
    from .neyvia_panes import SETTLE_S, call_panes
    site = root / "site"
    site.mkdir()
    page, css, image = site / "index.html", site / "a.css", root / "frame.png"
    page.write_text("<!doctype html><html><head><link rel=stylesheet href=a.css></head><body><h1>one</h1></body></html>", encoding="utf-8")
    css.write_text("h1{color:red}", encoding="utf-8")
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    outside = Path(tempfile.gettempdir()).resolve().parent / "not-an-artifact.html"
    stream = _Stream(port, [page, image, root / "nope.html", outside])
    try:
        opened = stream.wait(lambda frame: frame["path"] == str(page))
        require(opened, "the stream sends each watched file's current version when it opens")
        first = opened[1]
        stat = call_panes(root, "artifact.stat", {"path": str(page)})
        require(first["status"] == "ok" and first["version"] == stat["version"], "the opening version is artifact.stat's marker")
        missing = stream.wait(lambda frame: frame["path"] == str(root / "nope.html"))
        refused = stream.wait(lambda frame: frame["path"] == str(outside))
        require(missing and missing[1]["status"] == "missing", "a missing file is said to be missing, once")
        require(refused and refused[1]["status"] in {"refused", "missing"} and "text" not in refused[1], "a path the file guard refuses sends no content")
        require(all("text" not in frame for _, frame in stream.frames), "frames carry markers, never file content")

        # Quiet: nothing changes, nothing is sent.
        time.sleep(1.0)
        quiet_from = time.monotonic()
        time.sleep(1.5)
        quiet = stream.since(quiet_from)
        require(not quiet, "an unchanged file sends nothing")

        # One edit: pushed once, soon after it holds still.
        written = time.monotonic()
        page.write_text("<!doctype html><html><head><link rel=stylesheet href=a.css></head><body><h1>two</h1></body></html>", encoding="utf-8")
        pushed = stream.wait(lambda frame: frame["path"] == str(page) and frame["version"] != first["version"], 3)
        require(pushed, "a page edit is pushed")
        latency_ms = round((pushed[0] - written) * 1000)
        require(latency_ms < 600, f"a page edit arrives within 600 ms (took {latency_ms} ms)")
        require(pushed[0] - written >= SETTLE_S * 0.9, "a change is sent only after it holds still")

        # A stylesheet next to the page is part of it.
        before = pushed[1]["version"]
        css.write_text("h1{color:blue;font-size:3rem}", encoding="utf-8")
        sibling = stream.wait(lambda frame: frame["path"] == str(page) and frame["version"] != before, 3)
        require(sibling, "an edit to a file next to the page is pushed as a new page version")

        # A burst of writes is one settled update with the final bytes, not one per write.
        burst_from = time.monotonic()
        for index in range(6):
            image.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([48 + index]) * (64 + index))
            time.sleep(0.03)
        final = call_panes(root, "artifact.stat", {"path": str(image)})["version"]
        last = stream.wait(lambda frame: frame["path"] == str(image) and frame["version"] == final, 3)
        require(last, "the burst's final version arrives")
        time.sleep(0.4)
        burst = [frame for frame in stream.since(burst_from) if frame["path"] == str(image)]
        require(len(burst) <= 2, f"a burst of 6 writes sends at most 2 updates (sent {len(burst)})")
        return {"openingFrames": 4, "missing": missing[1]["status"], "refused": refused[1]["status"], "quietFrames": len(quiet),
                "pageEditMs": latency_ms, "siblingEditPushed": True, "burstWrites": 6, "burstUpdates": len(burst)}
    finally:
        stream.close()


def _scroll_procedure(root, port):
    from .neyvia_panes import SCROLL_HELPER, call_panes
    page = root / "scroll" / "index.html"
    page.parent.mkdir()
    source = b"<!doctype html><html><head><title>t</title></head><body style='height:3000px'>x</body></html>"
    page.write_bytes(source)
    url = call_panes(root, "artifact.open", {"path": str(page)})["url"]
    status, plain = _get(port, url)
    status_live, live = _get(port, url + "?nx-live=1")
    require(status == 200 and plain == source, "the page's own bytes are served as written")
    require(status_live == 200 and SCROLL_HELPER in live and live.replace(SCROLL_HELPER, b"") == source, "the live pane's copy adds only the scroll helper")
    require(live.lower().startswith(b"<!doctype html>"), "the helper goes after the doctype, so the page keeps standards mode")
    (page.parent / "a.css").write_bytes(b"body{}")
    _, css = _get(port, url.rsplit("/", 1)[0] + "/a.css?nx-live=1")
    require(css == b"body{}", "files other than pages are never changed")
    return {"plainUnchanged": True, "liveAddsHelperOnly": True, "doctypeFirst": True, "otherFilesUntouched": True}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    root = Path(scratch or tempfile.mkdtemp(prefix="artifact-push-")).resolve() / "artifact-push"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    server, port = _server(root)
    cases = []
    try:
        if wants("pane.artifact.push"):
            cases.append({"id": "artifact.push", "contracts": ["pane.artifact.push"], "ok": True,
                          "observed": {**_push_procedure(root, port), **_scroll_procedure(root, port)}})
    finally:
        server.shutdown()
        server.server_close()
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "real stream and page routes on a proof port, files in a scratch folder; nothing live is read"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
