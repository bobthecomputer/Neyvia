"""Remote (Other PCs: apps) proofs on a live loopback share (plan 37 B12).

The sharing PC is the production RemoteService and CuaService on a scratch root, served over the real peer HTTP route
(serve_http) on one loopback proof port. The other PC is a second production RemoteService on its own scratch root that
connects through that route. Only two things are stand-ins, and they are named here: the native Windows driver (a
scripted window with a text box, a password box and a button) and the host warning window (no native window is
shown on this PC). Everything between them — invites, capabilities, gates, redaction, Stop now, the shared log and
the manual runner — is the real code. No real other PC, Tailscale or desktop window is touched.
"""
from __future__ import annotations

import base64
import io
import os
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

MANUAL = "remote"
HOST_ROLE = 48501  # proof_ports role; outside the gate an allowlisted port from config/neyvia_remote.json
OUTSIDE_GATE_PORT = 48957
WINDOW_ID = 4242
WINDOW = {"windowId": WINDOW_ID, "pid": 7777, "exe": r"C:\ScratchApps\notes-app.exe", "processStartTime": "2026-10-15T10:00:00.0000000Z",
          "processName": "notes-app", "title": "Scratch notes", "bounds": {"x": 100, "y": 100, "width": 320, "height": 200}, "minimized": False}
SECRET = "hunter2-scratch"


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _check(chapter, key, observed, misses, **kwargs):
    from .manual_check_proof import require
    return require(MANUAL, chapter, key, observed, misses=misses, **kwargs)


def _png():
    from PIL import Image
    picture = Image.new("RGB", (320, 200), (238, 242, 236))
    encoded = io.BytesIO()
    picture.save(encoded, format="PNG")
    return base64.b64encode(encoded.getvalue()).decode()


class _FakeNative:
    """Stand-in for the Windows driver: one allowed window with a title box, a password box and a button.

    The password box deliberately reports its value, the way a misbehaving driver could, so the proof shows the
    Python layer drops it."""

    def __init__(self):
        self.generation, self.input_generation, self.actions = 0, 0, []
        self.capture = _png()
        self.lock = threading.Lock()

    def tree(self):
        def at(x, y):
            return {"x": 100 + x, "y": 100 + y, "width": 120, "height": 24}
        return [{"id": "e-title", "role": "Edit", "name": "Note title", "enabled": True, "offscreen": False, "bounds": at(10, 10),
                 "patterns": ["value"], "value": "Shopping list", "className": "Edit", "isPassword": False},
                {"id": "e-pass", "role": "Edit", "name": "Vault password", "enabled": True, "offscreen": False, "bounds": at(10, 50),
                 "patterns": ["value"], "value": SECRET, "className": "Edit", "isPassword": True},
                {"id": "e-add", "role": "Button", "name": "Add item", "enabled": True, "offscreen": False, "bounds": at(10, 90),
                 "patterns": ["invoke"], "className": "WindowsForms10.BUTTON.app.0.1", "nativeWindowHandle": 4243}]

    def request(self, op, args=None, timeout=20, *, preflight=None):
        args = args or {}
        if op == "status":
            return {"hooksReady": True, "foregroundWindowId": "99", "foregroundGeneration": 0,
                    "inputGeneration": self.input_generation, "cursor": [5, 5]}
        if op == "windows":
            return [dict(WINDOW)]
        if op == "window":
            if str(args.get("windowId")) != str(WINDOW_ID):
                raise ValueError("window_target_not_found")
            return dict(WINDOW)
        if op == "remoteGuard":
            return {"ok": True}
        if op == "remoteObserve":
            return {"observation": {"tree": self.tree(), "truncated": False},
                    "capture": {"width": 320, "height": 200, "pngBase64": self.capture} if args.get("image") else None}
        if op == "remoteAction":
            if preflight:
                preflight()
            with self.lock:
                self.actions.append({k: args.get(k) for k in ("elementId", "action", "text")})
            return {"effect": "confirmed", "mechanism": "uia"}
        raise ValueError("The proof driver does not support " + op)

    def close(self):
        pass


class _FakeIndicator:
    """Stand-in for the host warning window (no native window opens during the proof)."""
    made = []

    def __init__(self, stopped):
        self.stopped, self.window_id, self.closed = stopped, 9000 + len(self.made), False
        self.proc = SimpleNamespace(poll=lambda: 0 if self.closed else None)
        self.made.append(self)

    def heartbeat(self):
        pass

    def close(self):
        self.closed = True
        self.stopped.set()


@contextmanager
def _share(base):
    from . import neyvia_remote
    from .neyvia_cua import CuaService
    from .neyvia_remote import RemoteService, serve_http
    base = Path(base)
    roots = SimpleNamespace(host=(base / "host").resolve(), other=(base / "other").resolve(), third=(base / "third").resolve())
    for root in vars(roots).values():
        root.mkdir(parents=True, exist_ok=True)
    if os.environ.get("NEYVIA_PROOF_ALLOWED_PORTS"):
        from .proof_ports import proof_port
        port = proof_port(HOST_ROLE)
    else:
        port = OUTSIDE_GATE_PORT
    saved_env = {key: os.environ.get(key) for key in ("NEYVIA_REMOTE_PROOF_LOOPBACK", "NEYVIA_REMOTE_PROOF_PORTS")}
    os.environ.update(NEYVIA_REMOTE_PROOF_LOOPBACK="1", NEYVIA_REMOTE_PROOF_PORTS=str(port))
    saved_indicator = neyvia_remote.Indicator
    neyvia_remote.Indicator = _FakeIndicator
    native = _FakeNative()
    cua = CuaService(roots.host)
    cua.native = native
    host = RemoteService(roots.host)
    host._cua = cua
    with neyvia_remote._LOCK:
        neyvia_remote._SERVICES[str(roots.host)] = host
    owner = SimpleNamespace(root=roots.host)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def dispatch(self):
            parsed = urlsplit(self.path)
            if parsed.path.startswith("/api/ui/remote/peer/"):
                serve_http(owner, self, parsed, self.command)
            else:
                self.send_error(404)
        do_GET = do_POST = dispatch

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(host=host, cua=cua, native=native, url=f"http://127.0.0.1:{port}", roots=roots,
                              other=neyvia_remote.service_for(roots.other), third=neyvia_remote.service_for(roots.third))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        with neyvia_remote._LOCK:
            services = [neyvia_remote._SERVICES.pop(str(root), None) for root in vars(roots).values()]
        for service in services:
            if service:
                service.close()
        cua.stopped.set()
        neyvia_remote.Indicator = saved_indicator
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _enable(share, minutes=5):
    shared = share.host.request("enable", {"windowIds": [WINDOW_ID], "minutes": minutes, "name": "Scratch notes"}, host=True)
    _require(shared["session"]["status"] == "enabled" and shared["session"]["indicator"]["visible"], "the share did not start with its warning")
    return shared


def _connect(share, invite, who=None):
    return (who or share.other).request("connect", {"url": share.url, "invite": invite})["connection"]


def _refused(call, code, status=None):
    """``code``/``status`` may each be one value or a set of accepted values."""
    from .neyvia_remote import RemoteError
    codes = code if isinstance(code, set) else {code}
    statuses = status if isinstance(status, set) else {status}
    try:
        call()
    except RemoteError as error:
        _require(error.code in codes and (status is None or error.status in statuses), f"refused with {error.code} {error.status}, not {code}")
        return {"code": error.code, "status": error.status}
    raise AssertionError("expected a refusal: " + str(code))


def _grant(share, session_id):
    return share.host.grants[session_id]


def _invite(share):
    shared = _enable(share)
    invite, session_id = shared["invite"], shared["session"]["id"]
    connection = _connect(share, invite)
    _require(connection["status"] == "connected" and connection["sessionId"] == session_id, "the first redeem did not connect")
    _require("_capability" not in connection and "capability" not in connection, "the connection view shows its capability")
    host_view = next(row for row in share.host.state()["sessions"] if row["id"] == session_id)
    _require(host_view["status"] == "connected" and _grant(share, session_id)["inviteHash"] is None, "the invite survived its redeem")
    again = _refused(lambda: _connect(share, invite, share.third), "invite_invalid", 401)
    made_up = _refused(lambda: _connect(share, "x" * 43, share.third), "invite_invalid", 401)
    late = _enable(share)
    _grant(share, late["session"]["id"])["inviteExpires"] = time.monotonic() - 1
    expired = _refused(lambda: _connect(share, late["invite"], share.third), "invite_invalid", 401)
    capability = share.other.connections[connection["id"]]["_capability"]
    stolen = _refused(lambda: share.host.authorize("Neyvia-Remote " + capability, share.third.controller, "127.0.0.1"), "capability_invalid", 401)
    windows = share.other.request("windows", {"connectionId": connection["id"]})["windows"]
    _require([row["window_id"] for row in windows] == [WINDOW_ID], "the connected PC cannot see the allowed window")
    share.host.request("kill", {}, host=True)
    return {"firstRedeem": "connected", "sameCodeAgain": again, "madeUpCode": made_up, "expiredCode": expired,
            "capabilityFromAnotherPc": stolen, "inviteKeptAfterRedeem": False}


def _stopped(share, session_id, reason, seconds=4):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        row = next(row for row in share.host.state()["sessions"] if row["id"] == session_id)
        if row["status"] == "stopped":
            return row
        time.sleep(.05)
    raise AssertionError("the share did not stop for " + reason)


def _kill(share):
    shared = _enable(share)
    connection = _connect(share, shared["invite"])
    share.other.request("snapshot", {"connectionId": connection["id"], "windowId": WINDOW_ID})
    started = time.perf_counter()
    killed = share.host.request("kill", {"sessionId": shared["session"]["id"]}, host=True)
    stop_ms = round((time.perf_counter() - started) * 1000, 1)
    row = killed["sessions"][0]
    _require(row["status"] == "stopped" and row["reason"] == "host_stop" and row["indicator"]["visible"] is False, "Stop now left the share live")
    grant = _grant(share, shared["session"]["id"])
    _require(grant["inviteHash"] is None and grant["tokenHash"] is None and grant["cua"]["status"] == "ended", "Stop now left a capability or session")
    # The capability died with the share, so the other PC's next look is refused and its connection turns stopped.
    look = _refused(lambda: share.other.request("snapshot", {"connectionId": connection["id"], "windowId": WINDOW_ID}),
                    {"capability_invalid", "session_stopped"}, {401, 409})
    _require(share.other.connections[connection["id"]]["status"] == "stopped", "the other PC's connection still reads connected")
    typed = _refused(lambda: share.other.request("input", {"connectionId": connection["id"], "windowId": WINDOW_ID, "kind": "type_text",
                                                             "element_token": "e-title", "text": "late"}), "session_stopped", 409)
    _require(not any(row["text"] == "late" for row in share.native.actions), "input reached the window after Stop now")
    # Closing the host warning stops the share the same way.
    closing = _enable(share)
    closing_connection = _connect(share, closing["invite"])
    _grant(share, closing["session"]["id"])["indicator"].close()
    closed = _refused(lambda: share.other.request("windows", {"connectionId": closing_connection["id"]}),
                      {"host_indicator_missing", "session_stopped", "capability_invalid"}, {401, 409})
    closed_row = _stopped(share, closing["session"]["id"], "a closed warning")
    # Real input on the sharing PC (its own mouse or keyboard) takes the app back.
    taken = _enable(share)
    taken_connection = _connect(share, taken["invite"])
    share.native.input_generation += 1
    taken_row = _stopped(share, taken["session"]["id"], "host input")
    after_input = _refused(lambda: share.other.request("windows", {"connectionId": taken_connection["id"]}),
                           {"host_takeover", "session_stopped", "capability_invalid"}, {401, 409})
    _require(share.other.connections[taken_connection["id"]]["status"] == "stopped", "the other PC still reads connected after host input")
    return {"stopNowMs": stop_ms, "afterStop": {"look": look, "type": typed}, "connectionAfter": "stopped",
            "warningClosed": {"reason": closed_row["reason"], "refused": closed},
            "hostInput": {"reason": taken_row["reason"], "refused": after_input}}


def _password(share):
    shared = _enable(share)
    connection = _connect(share, shared["invite"])
    ident = {"connectionId": connection["id"], "windowId": WINDOW_ID}
    snapshot = share.other.request("snapshot", ident)
    elements = {row["element_token"]: row for row in snapshot["elements"]}
    secret = elements["e-pass"]
    _require(secret["protected"] is True and "value" not in secret and secret["actions"] == [], "the password field left with a value or actions")
    _require(elements["e-title"].get("value") == "Shopping list" and "set_value" in elements["e-title"]["actions"], "the ordinary text box lost its value")
    held = share.cua.snapshots[(_grant(share, shared["session"]["id"])["cua"]["id"], str(WINDOW_ID))]["data"]["elements"]
    _require(not any(row.get("value") == SECRET for row in held), "the sharing PC's own projection kept the password value")
    _require(SECRET not in repr(snapshot), "the password text reached the other PC")
    before = len(share.native.actions)
    refused = _refused(lambda: share.other.request("input", {**ident, "kind": "type_text", "element_token": "e-pass", "text": "guess"}),
                       "background_input_refused", 409)
    _require(len(share.native.actions) == before, "typing into the password box reached the native driver")
    landed = share.other.request("input", {**ident, "kind": "type_text", "element_token": "e-title", "text": "milk"})
    _require(share.native.actions[-1] == {"elementId": "e-title", "action": "editAppend", "text": "milk"}, "the ordinary text box did not get the text")
    log = share.other.request("log", {"connectionId": connection["id"]})
    _require("milk" not in repr(log["entries"]) and SECRET not in repr(log["entries"]), "the shared log kept typed text")
    share.host.request("kill", {}, host=True)
    return {"passwordField": {"protected": True, "value": "absent", "actions": []}, "typingRefused": refused,
            "nativeActionsForPassword": 0, "ordinaryBox": landed.get("status"), "logKeepsTypedText": False}


def _gateway(root):
    from .neyvia_gateway import NeyviaToolGateway
    return NeyviaToolGateway(Path(root), allow_mutations=True, action_scope="proofs-remote", permission_mode="full-access")


def _run(root, chapter, procedure, inputs):
    from .neyvia_manuals import unwrap
    answer = unwrap(_gateway(root).call_native("neyvia.manual.run", {"id": MANUAL, "chapter": chapter, "procedure": procedure, "inputs": inputs}))
    _require(answer.get("ok") is True and answer.get("status") == "completed", procedure + " did not complete: " + str(answer.get("error")))
    seen = {row["check"]: row["passed"] for row in answer.get("checks", [])}
    _require(seen and all(seen.values()), procedure + " checks did not pass: " + str(seen))
    return seen


def _bound(share):
    shared = _enable(share)
    connection = _connect(share, shared["invite"])
    ident = {"connectionId": connection["id"], "windowId": WINDOW_ID}
    snap = share.other.request("snapshot", ident)
    share.other.request("input", {**ident, "kind": "type_text", "element_token": "e-title", "text": "eggs"})
    host_state = share.host.request("state", {})
    live = [row for row in host_state["sessions"] if row["status"] in {"enabled", "connected"}]
    warning = _check("user-side", "warning-live", host_state, tool="neyvia.remote.state", args={},
                     misses=[{**host_state, "sessions": [{**row, "indicator": {**row["indicator"], "visible": False}} for row in live]},
                             {**host_state, "sessions": [{**row, "status": "stopped"} for row in host_state["sessions"]]}])
    other_state = share.other.request("state", {})
    mine = next(row for row in other_state["connections"] if row["id"] == connection["id"])
    connected = _check("user-side", "connected", other_state, inputs=ident, tool="neyvia.remote.state",
                       misses=[{**other_state, "connections": [{**mine, "status": "stopped"}]},
                               {**other_state, "connections": [{**mine, "_capability": "leaked"}]},
                               {**other_state, "connections": [{**mine, "id": "rc-other"}]}])
    windows = share.other.request("windows", {"connectionId": connection["id"]})
    allowed = _check("user-side", "windows-allowed", windows, inputs=ident, args={"connectionId": connection["id"]},
                     misses=[{"windows": []}, {"windows": [{**windows["windows"][0], "allowed": False}]},
                             {"windows": [{**windows["windows"][0], "window_id": 1}]}])
    view = _check("user-side", "view-live", snap, inputs=ident, args=ident,
                  misses=[{**snap, "window_id": 1}, {**snap, "elements": []}, {k: v for k, v in snap.items() if k != "capture_id"}])
    leaked = [{**row, "value": SECRET} if row["protected"] else row for row in snap["elements"]]
    acting = [{**row, "actions": ["set_value"]} if row["protected"] else row for row in snap["elements"]]
    no_leak = _check("user-side", "no-secret-leak", snap, inputs=ident, args=ident,
                     misses=[{**snap, "elements": leaked}, {**snap, "elements": acting}])
    _check("overview", "no-secret-leak", snap, inputs=ident, misses=[{**snap, "elements": leaked}])
    _check("overview", "window-visible", snap, inputs=ident, misses=[{**snap, "window_id": 1}])
    log = share.other.request("log", {"connectionId": connection["id"]})
    remote_rows = [row for row in log["entries"] if row["by"] == "remote"]
    landed = _check("user-side", "effect-landed", log, inputs=ident, args={"connectionId": connection["id"]},
                    misses=[{**log, "entries": [{**row, "args": {"text": "eggs"}} for row in log["entries"]]},
                            {**log, "entries": [row for row in log["entries"] if row["by"] != "remote"]},
                            {**log, "entries": [{**row, "status": "refused"} for row in remote_rows]},
                            {**log, "entries": [{**row, "result": {**row["result"], "summary": "typed eggs"}} for row in log["entries"]]}])
    runs = {"observe-allowed-window": _run(share.roots.other, "user-side", "observe-allowed-window", ident),
            "confirm-remote-effect": _run(share.roots.other, "user-side", "confirm-remote-effect", {"connectionId": connection["id"]})}
    runs["see-sharing-warning"] = _run(share.roots.host, "user-side", "see-sharing-warning", {})
    share.host.request("kill", {}, host=True)
    return {"warningLive": warning, "connected": connected, "windowsAllowed": allowed, "viewLive": view, "noSecretLeak": no_leak,
            "effectLanded": landed, "manualRuns": runs,
            "standIns": "native Windows driver and host warning window are scripted stand-ins; everything else is the real code"}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proof-remote-"))
    chosen = [(identity, action) for identity, action in [("remote.invite.single-use", _invite), ("remote.kill.stops-now", _kill),
                                                          ("remote.password.refused", _password), ("remote.checks.bound", _bound)]
              if wants(identity)]
    if not chosen:
        return {"ok": False, "cases": [], "contracts": []}
    cases = []
    try:
        with _share(base / "share") as share:
            for identity, action in chosen:
                try:
                    cases.append({"id": identity, "contracts": [identity], "ok": True, "observed": action(share)})
                except Exception as error:  # noqa: BLE001 - the case records why
                    cases.append({"id": identity, "contracts": [identity], "ok": False, "error": f"{type(error).__name__}: {error}"[:900]})
                finally:
                    share.host.request("kill", {}, host=True)
    except Exception as error:  # noqa: BLE001 - the share itself failed: every chosen case records it
        cases += [{"id": identity, "contracts": [identity], "ok": False, "error": f"share: {type(error).__name__}: {error}"[:900]}
                  for identity, _ in chosen if identity not in {row["id"] for row in cases}]
    return {"ok": bool(cases) and all(row["ok"] for row in cases), "cases": cases,
            "contracts": [row["id"] for row in cases if row["ok"]]}
