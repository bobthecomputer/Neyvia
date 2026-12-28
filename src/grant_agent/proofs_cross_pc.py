"""Cross-PC proofs over two really paired loopback peers (plan 37 B12).

Two production Devices services, each on its own scratch root and its own loopback HTTP listener (serve_peer), pair
through the real request/approve flow with DPAPI-protected tokens. Every fixture file lives inside the two scratch
roots. Nothing here discovers PCs, touches Tailscale, port 47881 or a real other PC.
"""
from __future__ import annotations

import base64
import hashlib
import os
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

MANUAL, CHAPTER = "cross-pc", "overview"
LEFT_ROLE, RIGHT_ROLE = 48501, 48502  # proof_ports roles; the gate maps them onto its assigned block


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _check(key, observed, misses, **kwargs):
    from .manual_check_proof import require
    return require(MANUAL, CHAPTER, key, observed, misses=misses, **kwargs)


@contextmanager
def _peers(base):
    """Two real Devices peers on loopback, paired through the production request/approve flow."""
    from .neyvia_devices import _instances, _instances_lock, devices_for, serve_peer
    from .proof_ports import proof_port
    base = Path(base)
    saved = {key: os.environ.get(key) for key in ("NEYVIA_PEER_ALLOW_LOOPBACK", "NEYVIA_PEER_DEFAULT_SHARE", "NEYVIA_PEER_DEFAULT_INBOX")}
    os.environ["NEYVIA_PEER_ALLOW_LOOPBACK"] = "1"
    roots = [base / "left", base / "right"]
    servers, threads, services, urls = [], [], [], []
    try:
        for root, role in zip(roots, (LEFT_ROLE, RIGHT_ROLE)):
            for folder in ("files/shared", "files/inbox", "files/received"):
                (root / folder).mkdir(parents=True, exist_ok=True)
            service = devices_for(root)
            backend = SimpleNamespace(root=root.resolve())

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"
                owner = backend

                def dispatch(self):
                    if not serve_peer(self.owner, self, urlsplit(self.path), self.command):
                        self.send_error(404)
                do_GET = do_POST = do_PUT = dispatch

                def log_message(self, *args):
                    pass
            server = ThreadingHTTPServer(("127.0.0.1", proof_port(role)), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            servers.append(server)
            threads.append(thread)
            url = f"http://127.0.0.1:{server.server_port}"
            with service.state() as state:
                state["url"] = url
            services.append(service)
            urls.append(url)
        left, right = services
        os.environ["NEYVIA_PEER_DEFAULT_SHARE"] = str((roots[0] / "files/shared").resolve())
        os.environ["NEYVIA_PEER_DEFAULT_INBOX"] = str((roots[0] / "files/inbox").resolve())
        left.pair({"url": urls[1], "name": "scratch right"})
        request = right.snapshot()["requests"][0]
        right.approve({"request": request["id"], "folders": [{"path": str((roots[1] / "files/shared").resolve()), "write": False}],
                       "inbox": str((roots[1] / "files/inbox").resolve())})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and left.snapshot()["devices"][0]["status"] != "paired":
            time.sleep(.05)
        _require(left.snapshot()["devices"][0]["status"] == "paired", "the two scratch peers did not pair")
        yield SimpleNamespace(roots=[root.resolve() for root in roots], left=left, right=right, urls=urls,
                              device=left.snapshot()["devices"][0]["id"], back=right.snapshot()["devices"][0]["id"])
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join(timeout=3)
        with _instances_lock:
            for root in roots:
                _instances.pop(str(root.resolve()), None)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _fixtures(peers):
    shared = peers.roots[1] / "files/shared"
    text = shared / "note.txt"
    text.write_bytes(("Cross-PC scratch note\n" + "line two with words\n" * 20).encode())
    blob = shared / "pixels.bin"
    blob.write_bytes(bytes(range(256)) * 9)
    first = shared / "first.txt"
    first.write_bytes(b"first take\n")
    second = shared / "second.txt"
    second.write_bytes(b"second take, a little longer\n")
    outgoing = peers.roots[0] / "files/shared/outgoing.txt"
    outgoing.write_bytes(b"sent from the left scratch peer\n")
    return SimpleNamespace(text=text, blob=blob, first=first, second=second, outgoing=outgoing)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _fetch(peers, source, wait=30):
    from .neyvia_devices import call_devices
    result = call_devices(peers.roots[0], "files.fetch", {"device": peers.device, "from": str(source),
                                                          "to": str(peers.roots[0] / "files/received"), "wait": wait})
    _require(result["transfer"]["status"] == "done", "Take did not finish: " + str(result["transfer"].get("error")))
    return result["transfer"]


def _gateway(root):
    from .neyvia_gateway import NeyviaToolGateway
    return NeyviaToolGateway(Path(root), allow_mutations=True, action_scope="proofs-cross-pc", permission_mode="full-access")


def _run(gateway, procedure, inputs, decision=None):
    from .neyvia_manuals import unwrap
    first = unwrap(gateway.call_native("neyvia.manual.run", {"id": MANUAL, "procedure": procedure, "inputs": inputs}))
    if decision is None:
        return first
    _require(first.get("status") == "judge", procedure + " should stop at its judgement, got " + str(first.get("status")) + " " + str(first.get("error")))
    name, option = decision
    _require(first["judge"]["id"] == name, procedure + " stopped at " + first["judge"]["id"])
    return unwrap(gateway.call_native("neyvia.manual.run", {"id": MANUAL, "procedure": procedure, "runId": first["runId"],
                                                            "decisions": {name: option}}))


def _passed(run, *keys):
    _require(run.get("ok") is True and run.get("status") == "completed", "manual run did not complete: " + str(run.get("error")))
    seen = {row["check"]: row["passed"] for row in run.get("checks", [])}
    _require(all(seen.get(key) is True for key in keys), "manual checks not all passed: " + str(seen))
    return seen


class _Session:
    """One paired scratch pair for every case (pairing and the gateway are the slow parts)."""

    def __init__(self, base):
        self.base, self._stack, self._gateway = Path(base), None, None

    def __enter__(self):
        from contextlib import ExitStack
        self._stack = ExitStack()
        self.peers = self._stack.enter_context(_peers(self.base))
        self.files = _fixtures(self.peers)
        return self

    def gateway(self):
        if self._gateway is None:
            self._gateway = _gateway(self.peers.roots[0])
        return self._gateway

    def __exit__(self, *exc):
        self._stack.close()


def _newest_first(session):
    from .neyvia_devices import call_devices
    peers, files = session.peers, session.files
    older = _fetch(peers, files.first)
    time.sleep(.01)
    newer = _fetch(peers, files.second)
    listed = call_devices(peers.roots[0], "transfers", {})["transfers"]
    snapshot = call_devices(peers.roots[0], "list", {})
    _require([row["id"] for row in listed[:2]] == [newer["id"], older["id"]], "transfers() is not newest first")
    _require([row["id"] for row in snapshot["transfers"][:2]] == [newer["id"], older["id"]], "devices.list is not newest first")
    # 31 older finished rows in the real store: the list still starts with the newest and stops at 30.
    with peers.left.state() as state:
        for index in range(31):
            ident = f"old{index:02d}" + "0" * 27
            state["transfers"][ident] = {**older, "id": ident, "startedAt": f"2020-01-01T00:00:{index:02d}.000000Z"}
    capped = call_devices(peers.roots[0], "transfers", {})["transfers"]
    capped_list = call_devices(peers.roots[0], "list", {})
    _require(len(capped) == 30 and capped[0]["id"] == newer["id"] and capped[1]["id"] == older["id"], "transfers() lost the newest rows past 30")
    _require([row["startedAt"] for row in capped] == sorted((row["startedAt"] for row in capped), reverse=True), "transfers() is not ordered newest first")
    listed_check = _check("listed", capped_list,
                          misses=[{**capped_list, "transfers": capped_list["transfers"] + [capped_list["transfers"][-1]]},
                                  {key: value for key, value in capped_list.items() if key != "tailnet"},
                                  {**capped_list, "tailnet": "probing"}], tool="neyvia.devices.list", args={})
    by_id = call_devices(peers.roots[0], "transfers", {"id": older["id"]})["transfers"]
    _require([row["id"] for row in by_id] == [older["id"]], "transfers(id) does not select that transfer")
    return {"newestFirst": [row["id"][:8] for row in listed[:2]], "cappedAt": len(capped), "firstAfterCap": capped[0]["id"] == newer["id"],
            "listedCheck": listed_check}


def _read_checks(session):
    from .neyvia_devices import call_devices
    peers, files = session.peers, session.files
    root = peers.roots[0]
    device = peers.device
    snapshot = call_devices(root, "list", {})
    listed = _check("listed", snapshot, misses=[{**snapshot, "here": None}, {"devices": snapshot["devices"]}], tool="neyvia.devices.list", args={})
    places = call_devices(root, "files.list", {"device": device})
    inputs = {"device": device}
    places_seen = _check("places-seen", places, inputs=inputs, args=inputs,
                         misses=[{**places, "device": peers.back},
                                 {**places, "places": [row for row in places["places"] if row["kind"] != "inbox"]},
                                 {**places, "ok": False}])
    stat = call_devices(root, "files.stat", {"device": device, "path": str(files.text)})
    stat_inputs = {"device": device, "from": str(files.text)}
    source_seen = _check("source-seen", stat, inputs=stat_inputs, args={"device": device, "path": str(files.text)},
                         misses=[{**stat, "ok": False}, {**stat, "device": peers.back}, {k: v for k, v in stat.items() if k != "kind"}])
    whole = files.text.read_bytes()
    range_inputs = {"device": device, "path": str(files.text), "offset": 6, "length": 40}
    text_range = call_devices(root, "files.read", range_inputs)
    _require(text_range["content"].encode() == whole[6:46] and text_range["encoding"] == "utf-8", "text range bytes differ from the source")
    range_read = _check("range-read", text_range, inputs=range_inputs, args=range_inputs,
                        misses=[{**text_range, "ok": False}, {**text_range, "path": str(files.blob)}, {**text_range, "offset": 0},
                                {**text_range, "length": 2_000_000}, {**text_range, "encoding": "latin-1"},
                                {k: v for k, v in text_range.items() if k != "content"}])
    blob_inputs = {"device": device, "path": str(files.blob), "offset": 256, "length": 512}
    blob_range = call_devices(root, "files.read", blob_inputs)
    _require(blob_range["encoding"] == "base64" and base64.b64decode(blob_range["content"]) == files.blob.read_bytes()[256:768],
             "binary range bytes differ from the source")
    _check("range-read", blob_range, inputs=blob_inputs, misses=[{**blob_range, "device": peers.back}])
    try:
        call_devices(root, "files.read", {"device": device, "path": str(peers.roots[1] / "files/received/secret.txt"), "length": 10})
        outside = False
    except (ValueError, OSError) as error:
        outside = "not shared" in str(error) or "Nothing" in str(error) or getattr(error, "status", 0) in {400, 403}
    _require(outside, "a path outside the shares was readable")
    gateway = session.gateway()
    see = _passed(_run(gateway, "see-other-pcs", {}), "listed")
    ranged = _run(gateway, "read-remote-range", range_inputs, ("remote-identity", "read"))
    ranged_checks = _passed(ranged, "listed", "range-read")
    _require(ranged["results"]["range"]["content"].encode() == whole[6:46], "manual read-remote-range returned other bytes")
    stopped = root / "files/received-stopped"
    stopped.mkdir(exist_ok=True)
    inbox_before = sorted(path.name for path in (peers.roots[1] / "files/inbox").iterdir())
    take = _passed(_run(gateway, "take-file", {"device": device, "from": str(files.text), "to": str(stopped)},
                        ("take-or-stop", "stop")), "source-seen")
    send = _passed(_run(gateway, "send-to-inbox", {"device": device, "from": str(files.outgoing)}, ("send-destination", "stop")),
                   "places-seen")
    _require(not any(stopped.iterdir()) and sorted(path.name for path in (peers.roots[1] / "files/inbox").iterdir()) == inbox_before,
             "a stopped Take/Send still copied a file")
    return {"listed": listed, "placesSeen": places_seen, "sourceSeen": source_seen, "rangeRead": range_read,
            "binaryRange": blob_range["length"], "outsideShareRefused": outside,
            "manualRuns": {"see-other-pcs": see, "read-remote-range": ranged_checks, "take-file(stop)": take, "send-to-inbox(stop)": send}}


def _integrity(session):
    from .neyvia_devices import call_devices
    peers, files = session.peers, session.files
    root = peers.roots[0]
    taken = _fetch(peers, files.text)
    copy = Path(taken["to"])
    _require(taken["error"] == "" and taken["sha256"] == _sha(files.text) == _sha(copy), "Take hash differs from the source or the copy")
    row = call_devices(root, "transfers", {"id": taken["id"]})
    misses = [{"transfers": [{**row["transfers"][0], "status": "running"}]},
              {"transfers": [{**row["transfers"][0], "status": "failed", "error": "The file changed while reading"}]},
              {"transfers": [{**row["transfers"][0], "sha256": ""}]},
              {"transfers": [{**row["transfers"][0], "error": "hash mismatch"}]},
              {"transfers": []}]
    done = _check("transfer-done", row, inputs={"id": taken["id"], "to": str(copy), "size": taken["size"]}, misses=misses,
                  tool="neyvia.devices.transfers", args={"id": taken["id"]})
    fetched = _check("fresh-fetch-complete", row, results={"copied": {"transfer": taken}}, misses=misses, args={"id": taken["id"]})
    sent = call_devices(root, "files.send", {"device": peers.device, "from": str(files.outgoing), "wait": 30}, source="ui")["transfer"]
    received = Path(sent["to"])
    _require(sent["status"] == "done" and sent["error"] == "" and sent["sha256"] == _sha(files.outgoing) == _sha(received),
             "Send hash differs from the source or the received copy")
    sent_row = call_devices(root, "transfers", {"id": sent["id"]})
    sent_check = _check("fresh-send-complete", sent_row, results={"copied": {"transfer": sent}},
                        misses=[{"transfers": [{**sent_row["transfers"][0], "status": "verifying"}]}])
    gateway = session.gateway()
    verified = _passed(_run(gateway, "verify-taken-file", {"id": taken["id"], "to": str(copy), "size": taken["size"]},
                            ("copy-status", "verify-done")), "transfer-done", "received-size")
    fresh = _run(gateway, "copy-file-fetch-verified", {"device": peers.device, "from": str(files.blob), "to": str(root / "files/received")})
    fresh_checks = _passed(fresh, "fresh-fetch-complete")
    fresh_copy = Path(fresh["results"]["copied"]["transfer"]["to"])
    _require(_sha(fresh_copy) == _sha(files.blob) == fresh["checks"][0]["observed"]["transfers"][0]["sha256"],
             "manual copy-file-fetch-verified copy differs from the source")
    return {"take": {"sha256": taken["sha256"][:16], "equalsSourceAndCopy": True}, "transferDone": done, "freshFetch": fetched,
            "send": {"sha256": sent["sha256"][:16], "receivedIn": "right inbox"}, "freshSend": sent_check,
            "manualRuns": {"verify-taken-file": verified, "copy-file-fetch-verified": fresh_checks}}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proof-cross-pc-"))
    cases = []
    chosen = [(identity, action) for identity, action in [("xpc.transfers.newest-first", _newest_first), ("xpc.reads.checked", _read_checks),
                                                          ("xpc.transfer.integrity", _integrity)] if wants(identity)]
    if not chosen:
        return {"ok": False, "cases": [], "contracts": []}
    try:
        with _Session(base / "peers") as session:
            for identity, action in chosen:
                try:
                    cases.append({"id": identity, "contracts": [identity], "ok": True, "observed": action(session)})
                except Exception as error:  # noqa: BLE001 - the case records why
                    cases.append({"id": identity, "contracts": [identity], "ok": False, "error": f"{type(error).__name__}: {error}"[:900]})
    except Exception as error:  # noqa: BLE001 - pairing itself failed: every chosen case records it
        cases += [{"id": identity, "contracts": [identity], "ok": False, "error": f"pairing: {type(error).__name__}: {error}"[:900]}
                  for identity, _ in chosen if identity not in {row["id"] for row in cases}]
    return {"ok": bool(cases) and all(row["ok"] for row in cases), "cases": cases,
            "contracts": [row["id"] for row in cases if row["ok"]]}
