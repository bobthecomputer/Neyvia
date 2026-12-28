"""Native Obscura journeys: learned browser site manuals, and the owner's live picture of an agent tab.

The page is served only from an owned loopback fixture. Observations and
actions go through the production BrowserService and the admitted Obscura
engine; the checks below assert the returned native receipts.
"""
from __future__ import annotations

from .runs_root import p22
import json
import os
from pathlib import Path
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import uuid

CONTRACTS = ("browser.site-manual-journey",)
LIVE_CONTRACTS = ("browser.live-picture",)


def _own_port(port):
    """Refuse an occupied port rather than attaching to an unrelated listener."""
    from .browser_obscura import loopback_port_free
    if not loopback_port_free(port):
        raise OSError(f"Port {port} is in use")


def site_manual_journey(root: Path, receipt_root: Path) -> dict:
    from .neyvia_browser import BrowserService
    from .proof_ports import proof_port
    BACKEND_PORT, ENGINE_PORT = proof_port(48461), proof_port(48462)

    root = Path(root).resolve()
    receipt_root = Path(receipt_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    receipt_root.mkdir(parents=True, exist_ok=True)

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            query = parse_qs(urlsplit(self.path).query)
            variant = query.get("variant", ["first"])[0]
            if variant == "changed":
                form = '<label for="q">Find invoice</label><input id="q" name="invoice" type="text">'
                results = "Invoice 42"
            elif variant == "ambiguous":
                form = ('<label for="q1">Search catalog</label><input id="q1" name="first" type="search">'
                        '<label for="q2">Search catalog</label><input id="q2" name="second" type="search">')
                results = "Two matching controls"
            else:
                form = '<label for="q">Search catalog</label><input id="q" name="q" type="search">'
                results = "Catalog ready"
            body = ("<!doctype html><meta charset=utf-8><title>Local catalog</title>"
                    "<main><h1>Local catalog</h1>" + form + "<p id=results>" + results + "</p></main>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    _own_port(BACKEND_PORT)
    server = ThreadingHTTPServer(("127.0.0.1", BACKEND_PORT), Fixture)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="p22-browser-fixture", daemon=True)
    thread.start()

    prior_ports = os.environ.get("NEYVIA_BROWSER_PROOF_PORTS")
    os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = f"{BACKEND_PORT}-{ENGINE_PORT}"
    service = BrowserService(root)
    tab_id = None
    try:
        status = service.request("headless.start", {
            "port": ENGINE_PORT, "assignedPorts": [BACKEND_PORT, ENGINE_PORT],
            "allowLocalFixtures": True, "colorScheme": "light", "reducedMotion": "reduce",
        }, owner=True)
        if status.get("engine") != "obscura" or status.get("stealth") is not False or not status.get("connected"):
            raise ValueError("The admitted non-stealth Obscura engine did not start on its assigned port")

        base = f"http://127.0.0.1:{BACKEND_PORT}/fixture"
        opened = service.request("tab.open", {"url": base + "?variant=first", "engine": "obscura"}, owner=True)
        tab_id = opened["tabId"]
        service.request("tab.grant", {"tabId": tab_id, "enabled": True}, owner=True)

        learned = service.request("site.manual", {"tabId": tab_id}, owner=True)
        reopened = service.request("site.manual", {"tabId": tab_id}, owner=True)
        if learned.get("status") != "learned" or reopened.get("status") != "reused":
            raise ValueError("A fresh site manual was not reused after a fresh native observation: "
                             + json.dumps({"learned": learned.get("status"), "reopened": reopened.get("status"),
                                           "validation": reopened.get("validation"), "fingerprints": [learned.get("fingerprint"), reopened.get("fingerprint")]},
                                          ensure_ascii=False))
        if not reopened.get("validation", {}).get("structureMatches") or not reopened.get("controls"):
            raise ValueError("Reopened manual lacked its fresh matching observed controls")
        first_fingerprint = reopened["fingerprint"]

        service.request("tab.navigate", {"tabId": tab_id, "url": base + "?variant=changed"}, owner=True)
        changed = service.request("site.manual", {"tabId": tab_id}, owner=True)
        if (changed.get("status") != "relearned" or changed.get("fingerprint") == first_fingerprint
                or not changed.get("validation", {}).get("priorFactsDemoted")
                or not changed.get("quarantined")):
            raise ValueError("Changed native controls did not quarantine the stale learned facts")
        if any("variant=" in json.dumps(fact, ensure_ascii=False) for fact in changed["controls"]):
            raise ValueError("A site manual retained fixture query values in its learned controls")

        service.request("tab.navigate", {"tabId": tab_id, "url": base + "?variant=ambiguous"}, owner=True)
        observed = service.request("observe", {"tabId": tab_id}, owner=True)
        from .browser_site_manuals import action_batch
        refused = action_batch(service, {
            "tabId": tab_id, "revision": observed["revision"],
            "steps": [{"target": {"role": "textbox", "name": "Search catalog"},
                       "action": "fill", "value": "must not dispatch"}],
        }, owner=True, initial_observation=observed)
        if (refused.get("ok") is not False or refused.get("completed") != 0
                or refused.get("error", {}).get("code") != "ambiguous_target"
                or refused.get("receipts")):
            raise ValueError("Ambiguous semantic target was not refused before native action dispatch: "
                             + json.dumps({key: refused.get(key) for key in ("ok", "status", "completed", "error", "receipts")},
                                          ensure_ascii=False)
                             + "; observed controls=" + json.dumps([
                                 {key: row.get(key) for key in ("role", "name", "inputName", "actions", "enabled")}
                                 for row in observed.get("elements", []) if row.get("actions")], ensure_ascii=False))

        return {
            "engine": "obscura", "stealth": False, "assignedPorts": [BACKEND_PORT, ENGINE_PORT],
            "learnedThenReused": True, "changedStructureQuarantined": True,
            "ambiguousTargetRefusedBeforeDispatch": True,
            "manualTrust": reopened.get("trust"), "dispatchReceiptsOnRefusal": len(refused.get("receipts", [])),
        }
    finally:
        try:
            if tab_id:
                service.request("tab.close", {"tabId": tab_id}, owner=True)
        except Exception:
            pass
        try:
            if service.headless:
                service.request("headless.stop", {}, owner=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            if prior_ports is None:
                os.environ.pop("NEYVIA_BROWSER_PROOF_PORTS", None)
            else:
                os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = prior_ports



def live_picture_journey(root: Path) -> dict:
    """The owner's pane watches an agent tab live: sizing starts the picture, frames keep coming while the agent reads
    the page, an owner click reaches the page and shows in the next frame, Take over reuses the picture, idle stops it."""
    from .neyvia_browser import BrowserService
    from .proof_ports import proof_port
    from . import live_browser, live_view
    PAGE_PORT, ENGINE_PORT = proof_port(48461), proof_port(48462)
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    page = (b"<!doctype html><meta charset=utf-8><title>Ticker</title><body style='margin:0;font:16px sans-serif'>"
            b"<button id=b style='margin:12px;padding:8px 16px' onclick=\"this.textContent='Clicked '+(++n)\">Click me</button>"
            b"<div id=bar style='height:40px;background:#2f7d4f;width:0'></div><p id=t></p>"
            b"<script>let n=0,f=0;(function tick(){f++;bar.style.width=(f%100)+'%';t.textContent='Frame '+f;setTimeout(tick,16)})()</script>")

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *_args):
            return

    _own_port(PAGE_PORT)
    server = ThreadingHTTPServer(("127.0.0.1", PAGE_PORT), Fixture)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="live-picture-fixture", daemon=True)
    thread.start()
    prior_ports = os.environ.get("NEYVIA_BROWSER_PROOF_PORTS")
    os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = f"{PAGE_PORT}-{ENGINE_PORT}"
    service = BrowserService(root)
    call = lambda op, **args: service.request(op, args, owner=True)
    tab_id = None
    try:
        call("headless.start", port=ENGINE_PORT, assignedPorts=[PAGE_PORT, ENGINE_PORT], allowLocalFixtures=True,
             colorScheme="light", reducedMotion="reduce")
        tab_id = call("tab.open", url=f"http://127.0.0.1:{PAGE_PORT}/", engine="obscura")["tabId"]
        deadline = time.monotonic() + 20
        while not next(row for row in call("state")["tabs"] if row["id"] == tab_id).get("live"):
            if time.monotonic() > deadline:
                raise ValueError("The agent tab never became live")
            time.sleep(0.1)
        call("tab.grant", tabId=tab_id, enabled=True)

        began = time.perf_counter()
        sized = call("viewport", tabId=tab_id, width=900, height=600, scale=1)
        key = sized.get("liveKey")
        relay = live_view.get(key or "")
        if key != live_browser.key_for(tab_id) or relay is None:
            raise ValueError("Sizing the agent tab from the pane did not start its live picture: " + json.dumps(sized))
        relay.watching(+1)
        first = relay.wait(None, 5.0)
        first_ms = (time.perf_counter() - began) * 1000
        if first is None or (first[1], first[2]) != (900, 600) or first[4][:2] != b"\xff\xd8":
            raise ValueError("No JPEG frame at the page's size reached the viewer")

        def frames_for(seconds, until=None):
            count, seq, end = 0, first[0], time.monotonic() + seconds
            while time.monotonic() < end and not (until and until()):
                frame = relay.wait(seq, 0.5)
                if frame:
                    count, seq = count + 1, frame[0]
            return count

        watched_fps = frames_for(2.0) / 2.0
        if watched_fps < 20:
            raise ValueError(f"A changing page reached the pane at {watched_fps:.1f} frames a second")
        profile = next(row for row in call("state")["tabs"] if row["id"] == tab_id)["profileId"]
        worker = service.headless.profiles[profile]
        reads = [worker.submit("observe", tab_id) for _ in range(6)]
        started = time.monotonic()
        during = frames_for(30.0, until=reads[-1].done)
        for job in reads:
            job.result(timeout=60)
        if during < 1:
            raise ValueError("The picture froze while the agent read the page")

        seq = relay.wait(None, 1.0)[0]
        clicked_at = time.perf_counter()
        reply = live_view.command({"id": key, "action": "input", "events": [
            {"pointer": {"type": "down", "x": 0.07, "y": 0.04, "button": 0, "buttons": 1}},
            {"pointer": {"type": "up", "x": 0.07, "y": 0.04, "button": 0, "buttons": 0}}]})
        after_click = relay.wait(seq, 2.0)
        click_ms = (time.perf_counter() - clicked_at) * 1000
        button = next((row.get("name") for row in call("observe", tabId=tab_id)["elements"] if row.get("role") == "button"), "")
        if reply.get("sent") != 2 or after_click is None or button != "Clicked 1":
            raise ValueError(f"The owner's click did not reach the page through the live picture ({button!r})")

        call("tab.grant", tabId=tab_id, enabled=False)
        if live_view.get(call("live", tabId=tab_id)["key"]) is not relay:
            raise ValueError("Take over opened a second picture instead of reusing the pane's")
        call("tab.grant", tabId=tab_id, enabled=True)
        again = call("viewport", tabId=tab_id, width=900, height=600, scale=1)
        if live_view.get(again.get("liveKey") or "") is None:
            raise ValueError("After the hand-back the pane could not start its picture again")
        relay.watching(-1)
        stopped_at = time.monotonic()
        while live_view.get(again["liveKey"]) is not None and time.monotonic() - stopped_at < live_browser.WATCH_IDLE_S + 5:
            time.sleep(0.1)
        if live_view.get(again["liveKey"]) is not None:
            raise ValueError("A picture nobody watched kept running")
        return {"engine": "obscura", "firstFrameMs": round(first_ms, 1), "framesPerSecond": watched_fps,
                "framesWhileAgentRead": during, "agentReadMs": round((time.monotonic() - started) * 1000, 1),
                "clickToFrameMs": round(click_ms, 1), "takeOverReusedPicture": True,
                "idleStopS": round(time.monotonic() - stopped_at, 1)}
    finally:
        try:
            if tab_id:
                call("tab.close", tabId=tab_id)
        except Exception:
            pass
        try:
            if service.headless:
                call("headless.stop")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            if prior_ports is None:
                os.environ.pop("NEYVIA_BROWSER_PROOF_PORTS", None)
            else:
                os.environ["NEYVIA_BROWSER_PROOF_PORTS"] = prior_ports

def self_check(scratch: Path, receipt_root: Path | None = None) -> dict:
    from .contract_gate import wants

    scratch = Path(scratch).resolve()
    receipt_root = Path(receipt_root or (p22() / "browser-journey" / uuid.uuid4().hex))
    started = time.perf_counter()
    cases = []
    if wants(CONTRACTS):
        try:
            observed = site_manual_journey(scratch / uuid.uuid4().hex, receipt_root)
            cases.append({"id": CONTRACTS[0], "contracts": list(CONTRACTS), "ok": True, "observed": observed})
        except Exception as error:
            cases.append({"id": CONTRACTS[0], "contracts": list(CONTRACTS), "ok": False,
                          "error": f"{type(error).__name__}: {error}"})
    if wants(LIVE_CONTRACTS):
        try:
            observed = live_picture_journey(scratch / uuid.uuid4().hex)
            cases.append({"id": LIVE_CONTRACTS[0], "contracts": list(LIVE_CONTRACTS), "ok": True, "observed": observed})
        except Exception as error:
            cases.append({"id": LIVE_CONTRACTS[0], "contracts": list(LIVE_CONTRACTS), "ok": False,
                          "error": f"{type(error).__name__}: {error}"})
    report = {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
              "contracts": [contract for case in cases if case["ok"] for contract in case["contracts"]],
              "durationMs": round((time.perf_counter() - started) * 1000, 2)}
    scratch.mkdir(parents=True, exist_ok=True)
    receipt_root.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    (scratch / "outcomes.json").write_text(payload, encoding="utf-8")
    (receipt_root / "outcomes.json").write_text(payload, encoding="utf-8")
    return report
