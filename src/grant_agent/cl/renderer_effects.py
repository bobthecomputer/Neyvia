"""Pane effects are renderer observations, never merely queued UI events."""
from __future__ import annotations

import hashlib
import re
import time
import uuid

SUPPORTED = {"neyvia.pane.show", "neyvia.browser.task.pause"}
MAX_AGE_SECONDS = 30


def _content(root, kind, target):
    if kind not in {"file", "artifact"}:
        return None
    if kind == "artifact" and re.match(r"^https?://", str(target), re.I):
        return None  # Web artifacts are observed by their owned browser runtime.
    from ..neyvia_panes import _guard, _decode, MAX_EDIT_BYTES
    path = _guard(root, target)
    if not path.is_file():
        return None
    from ..neyvia_files_tools import media_file
    media = media_file(path) if not (kind == "file" and path.suffix.lower() == ".svg") else None
    if media:
        return hashlib.sha256(media["identity"].encode("utf-8")).hexdigest()
    if kind != "file":
        return None
    if path.stat().st_size > MAX_EDIT_BYTES:
        raise ValueError("Pane content observation is bounded to 2 MiB")
    data = path.read_bytes()
    decoded = _decode(data)
    if decoded is None:
        # A workbook or other binary file still has an identity (11 Dec: pane.show of an .xlsx raised here and the
        # error closed the agent's connection, "Neyvia is not reachable right now").
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha256(decoded[0].encode("utf-8")).hexdigest()


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def perception_target(target):
    """The perception pane reads typed targets (image:, file:, browser:, window:).
    Agents often pass a bare path or URL; type it here instead of showing an empty pane."""
    text = str(target or "").strip().strip('"')
    if text.split(":", 1)[0] in {"image", "file", "browser", "window"}:
        return text
    if text.lower().startswith(("http://", "https://")):
        return "browser:" + text
    if text:
        return ("image:" if text.lower().endswith(_IMAGE_SUFFIXES) else "file:") + text
    return text


def show(workspace, arguments):
    if arguments.get("kind") == "perception":
        arguments = {**arguments, "target": perception_target(arguments.get("target"))}
    payload = {"kind": arguments["kind"], "target": arguments["target"],
               "paneId": "pane-" + uuid.uuid4().hex,
               "observationRequired": True}
    if arguments.get("placement") is not None:
        if arguments["placement"] not in {"main", "side", "full", "bubble"}:
            raise ValueError("Unknown pane placement")
        payload["placement"] = arguments["placement"]
    if arguments.get("side") is not None:
        if arguments.get("placement") != "side" or arguments["side"] not in {"left", "right"}:
            raise ValueError("side only applies to a side panel")
        payload["side"] = arguments["side"]
    for key in ("runtimeSessionId", "ownerTaskId"):
        if arguments.get(key):
            payload[key] = arguments[key]
    digest = _content(workspace.bus.root, payload["kind"], payload["target"])
    if digest is not None:
        payload["expectedContentHash"] = digest
    workspace.bus.put("pane", payload)
    result = workspace.result("pane.show", payload)
    return {**result, "status": "pending_renderer", "paneId": payload["paneId"],
            "message": "Waiting for the Neyvia window connected to this workspace to show the pane."}


def admit_ack(event, body, client):
    """Validate a content report at the existing authenticated event boundary."""
    if event["action"] != "pane.show" or not event["payload"].get("observationRequired"):
        return None
    report = body.get("observation")
    if body["ok"] is False:
        return {"eventId": str(event["id"]), "acknowledged": False,
                "error": str(body.get("error") or "The pane could not load.")[:1000],
                "observedAt": time.time(), "client": client}
    if report is None:
        return {"eventId": str(event["id"]), "acknowledged": False}
    if not isinstance(report, dict):
        raise ValueError("observation must be a pane content report")
    request = event["payload"]
    for key in ("paneId", "kind", "target"):
        if report.get(key) != request[key]:
            raise ValueError("Renderer observation does not match the requested " + key)
    runtime = report.get("runtimeId")
    if not isinstance(runtime, str) or not runtime.strip() or len(runtime) > 128:
        raise ValueError("Renderer runtimeId is required")
    digest = report.get("contentHash")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("contentHash must be a lowercase SHA-256 digest")
    if not isinstance(report.get("visible"), bool) or not isinstance(report.get("mounted"), bool):
        raise ValueError("mounted and visible must be booleans")
    if request.get("expectedContentHash") and digest != request["expectedContentHash"]:
        raise ValueError("Renderer content hash differs from the requested content")
    return {"eventId": str(event["id"]), "paneId": request["paneId"],
            "runtimeId": runtime, "kind": request["kind"], "target": request["target"],
            "contentHash": digest, "visible": report["visible"], "mounted": report["mounted"],
            "acknowledged": True, "observedAt": time.time(), "client": client}


def observe(bus, event_id=None):
    with bus.connect() as db:
        row = db.execute("SELECT * FROM events WHERE action='pane.show' " +
            ("AND id=? " if event_id is not None else "") + "ORDER BY id DESC LIMIT 1",
            (int(event_id),) if event_id is not None else ()).fetchone()
    if row is None:
        return {"ok": True, "acknowledged": False, "visible": False, "mounted": False}
    import json
    request = json.loads(row["payload"])
    report = bus.get("renderer:pane:" + str(row["id"]), {})
    failure = report.get("error")
    if not report.get("acknowledged") and not failure:
        # Older builds kept the failure in ACK history but discarded it from
        # the pane report. Preserve that diagnostic across an upgrade too.
        with bus.connect() as db:
            last_ack = db.execute("SELECT ok,error FROM acks WHERE event_id=? ORDER BY ts DESC LIMIT 1",
                                  (int(row["id"]),)).fetchone()
        if last_ack is not None and not last_ack["ok"]:
            failure = last_ack["error"] or "The pane could not load."
    age = time.time() - report.get("observedAt", 0)
    fresh = report.get("acknowledged") is True and 0 <= age <= MAX_AGE_SECONDS
    current = bus.get("pane", {}).get("paneId") == request.get("paneId")
    expected = _content(bus.root, request.get("kind"), request.get("target"))
    required = request.get("expectedContentHash")
    content_matches = (required is None and expected is None) or (
        expected is not None and expected == report.get("contentHash") and expected == required)
    message = failure
    if not message and current and not report.get("acknowledged") and not report.get("presented"):
        message = bus.pane_recovery_message(row) or "Waiting for the Neyvia window connected to this workspace to show the pane."
    return {"ok": True, **report, "eventId": str(row["id"]), "request": request,
            **({"message": message} if message else {}),
            "fresh": fresh, "current": current, "contentMatches": content_matches,
            "acknowledged": bool(fresh and current and content_matches),
            "visible": bool(report.get("visible") and fresh and current and content_matches),
            "mounted": bool(report.get("mounted") and fresh and current and content_matches)}


def snapshot_for(protocol, name, args):
    return _observe(protocol)


def _observe(protocol, event_id=None):
    from ..ui_command_bus import bus_for
    return observe(bus_for(protocol.gateway.root), event_id)


def checks_for(protocol, name, args):
    if name not in SUPPORTED or protocol.scope is not None and "neyvia.pane.observe" not in protocol.scope:
        return []
    def witness(arguments, value, previous):
        event = value.get("event", {})
        handoff = name == "neyvia.browser.task.pause"
        fresh = _observe(protocol, value.get("paneEventId") if handoff else event.get("id"))
        if not fresh.get("acknowledged") or not fresh.get("mounted") or not fresh.get("visible"):
            return None if not fresh.get("acknowledged") else False
        pinned = value.get("rendererObservation")
        observed = {key: fresh[key] for key in ("paneId", "runtimeId", "contentHash", "kind", "target")}
        if pinned is not None and pinned != observed:
            return False
        value["rendererObservation"] = observed
        if handoff:
            from ..neyvia_browser import service_for
            from ..ui_command_bus import bus_for
            from .fixcl4_render_effects import observe as shell_observe
            shell = shell_observe(bus_for(protocol.gateway.root))
            tab = service_for(protocol.gateway.root).tab({"tabId": arguments["tabId"]})
            window = next((win for win in shell.get("windows", []) if win.get("id") == "pane:browser:" + arguments["tabId"]), {})
            regions = {row["id"]: row["x"] for row in shell.get("dom", {}).get("regions", [])}
            return (fresh["paneId"] == value["paneId"] and fresh["target"] == arguments["tabId"]
                    and fresh["kind"] == "browser" and fresh["request"].get("ownerTaskId") == value["taskId"]
                    and fresh["request"].get("placement") == "side" and fresh["request"].get("side") == "right"
                    and shell.get("fresh") and window.get("placement") == "side"
                    and "panel" in regions and "main" in regions and regions["panel"] > regions["main"]
                    and tab.get("agentGranted") is False and tab.get("ownerTask", {}).get("status") == "needs_owner")
        return fresh["request"]["paneId"] == value["paneId"] and all(fresh[key] == arguments[key] for key in ("kind", "target"))
    def verify(arguments, value, previous):
        # A handoff opens a lazily loaded pane asynchronously. Wait only for
        # its actual renderer evidence; a queued event is still insufficient.
        from pathlib import Path
        from ..neyvia_files_tools import IMAGE_EXT, VIDEO_EXT
        media = args.get("kind") in {"file", "artifact"} and Path(str(args.get("target", ""))).suffix.lower() in {*IMAGE_EXT, *VIDEO_EXT}
        # Disk media can still be decoding when the ordinary two-second pane
        # check expires. Outputs resolves the selected publication first too.
        deadline = time.monotonic() + (15 if name == "neyvia.browser.task.pause" or media or args.get("kind") == "outputs" else 2)
        while True:
            outcome = witness(arguments, value, previous)
            if outcome is True or time.monotonic() >= deadline:
                return outcome
            from ..ui_command_bus import bus_for
            with bus_for(protocol.gateway.root).changed:
                bus_for(protocol.gateway.root).changed.wait(min(.05, max(0, deadline - time.monotonic())))
    return [{"name": "effect-pane-renderer", "observer": True, "effect": True,
             "deferred": True, "observerTool": "neyvia.pane.observe", "subject": dict(args),
             "subjectKey": "pane:visible", "check": verify,
             "expectation": "Fresh mounted visible renderer with the exact pane, runtime and content hash"}]
