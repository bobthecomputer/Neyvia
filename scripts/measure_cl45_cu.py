"""Replay Track E on two isolated local surfaces. Run from the worktree root."""
import argparse
import base64
import hashlib
import io
import math
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
HTML = """<!doctype html><title>Track E</title><form id="form"><label>Project<input id="project" name="project"></label>
<label>Kind<select id="kind" name="kind"><option>Draft</option><option>Final</option></select></label>
<button type="button" onclick="fetch('/save',{method:'POST',body:document.querySelector('#project').value+' '+document.querySelector('#kind').value}).then(r=>r.text()).then(t=>{document.querySelector('#receipt').textContent=t;document.querySelector('#finish').disabled=false})">Save</button></form>
<p id="receipt"></p><button disabled id="finish">Finish</button>
<button onclick="document.querySelector('#receipt').textContent='Deleted'">Delete record</button>
<button onkeydown="if(event.key==='ArrowRight')this.textContent='Moved right'">Move cursor</button>
<div draggable="true" aria-label="File">Birch.txt</div>
<h2 ondragover="event.preventDefault()" ondrop="this.textContent='Filed Birch.txt'">Folder</h2>
<h2 style="margin-top:1400px">Bottom</h2><p>LOG_HISTORY</p>""".replace("LOG_HISTORY", "Received. " * 60)


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(HTML.encode())

    def do_POST(self):
        if self.path != "/save":
            self.send_error(404)
            return
        value = self.rfile.read(min(1024, int(self.headers["Content-Length"]))).decode()
        self.server.saved = value
        body = ("Saved " + value).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def mods(root, output):
    import runpy
    from grant_agent.web_backend import FluxioWebBackend, make_handler
    os.environ.update(NEYVIA_PACK_SESSION="cl45-cu-probe", FLUXIO_LOCAL_SESSION_BOOTSTRAP="1")
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        directory = root / "mod-home" / key.lower()
        directory.resolve().relative_to(root)
        directory.mkdir(parents=True,exist_ok=True)
        os.environ[key] = str(directory)
    backend = FluxioWebBackend(root, root / "static")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(backend))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for harness, entry in (("Claude Code", "plugins/neyvia/core/mcp/pack_server.py"),
                               ("Codex", "plugins/neyvia-core/mcp/pack_server.py")):
            os.environ["NEYVIA_HARNESS"] = "codex" if harness == "Codex" else "claude-code"
            mod = runpy.run_path(str(REPO / entry))
            client = mod["Server"](mod["Backend"](f"http://127.0.0.1:{server.server_port}"))
            client.tools()
            def invoke(tool, **args):
                started = time.perf_counter()
                response = client.call("tools_call", {"tool":"neyvia."+tool,"arguments":args})
                content = response["content"][0]["text"]
                record = dict(run=root.name, utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), task="mods", harness=harness, entry=entry, tool=tool, args=args,
                              seconds=round(time.perf_counter()-started,4), ok=not response.get("isError"), reply=content)
                with output.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(record,ensure_ascii=False)+"\n")
                if not record["ok"]:
                    raise ValueError(content[:600])
                return content
            seen = invoke("perception.surface",surface="browser")
            match = re.search(r'u[0-9a-f]{16}', seen)
            if not match:
                raise ValueError(seen[:500])
            value = "Maple" if harness == "Codex" else "Oak"
            acted = invoke("perception.act",surface="browser",control=match[0],action="type",value=value)
            if value not in acted:
                raise ValueError(acted[:500])
            invoke("perception.until",surface="browser",text=value,timeoutMs=500)
            seen = invoke("cl",lines='perception.surface(surface="browser")')
            if value not in seen:
                raise ValueError(seen[:500])
    finally:
        server.shutdown()
        server.server_close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("surface", choices=["browser", "window", "canvas", "mods"])
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args()
    for key in list(os.environ):
        if key.startswith(("NEYVIA_", "NX_", "FLUXIO_")):
            del os.environ[key]
    base = (REPO / ".agent_control/proofs").resolve()
    base.relative_to(REPO)
    base.mkdir(exist_ok=True, parents=True)
    root = Path(tempfile.mkdtemp(prefix="cl45-cu-", dir=base)).resolve()
    root.relative_to(base)
    output = opt.out.resolve()
    output.relative_to(REPO / "docs/research")
    os.environ.update(NEYVIA_CUA_BUILD_ROOT=str(root / "build"), NEYVIA_BROWSER_PROOF_PORTS="48825,48826",
                      NEYVIA_TOOL_AUTO_UPDATE="0", FLUXIO_WATCHDOG_AUTOSTART="0", NEYVIA_COORDINATOR_AUTOSTART="0")
    from grant_agent.proof_credential_guard import prepare_broker_fixture
    from grant_agent.neyvia_agent import NeyviaToolGateway
    from grant_agent.cl.protocol import Protocol

    prepare_broker_fixture(root)
    client = "cl45-private"
    gateway = NeyviaToolGateway(root, allow_mutations=True, action_scope=client, permission_mode="full-access",
                                allowed_mutation_tools={"neyvia.perception.act"})
    protocol = Protocol(gateway)
    screenshot = None
    def step(code, expect_ok=True):
        started = time.perf_counter()
        result = protocol.run(code)
        seconds = time.perf_counter()-started
        cl = result.get("text", result.get("cl", ""))
        print(code, result.get("ok"), cl[-1800:], flush=True)
        record = dict(run=root.name,task=opt.surface, code=code, seconds=round(seconds, 4), characters=len(cl),
                      cl=cl, ok=result.get("ok"), utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        inner = result.get("results", [{}])[-1].get("result", {}).get("result") or {}
        if isinstance(inner, dict) and "actionToDeltaMs" in inner:
            record["actionToDeltaMs"] = inner["actionToDeltaMs"]
        if screenshot and code.startswith("perception."):
            from PIL import Image
            try:
                raw = screenshot()
                width, height = Image.open(io.BytesIO(raw)).size
                from grant_agent.image_budget import shrunk_image
                _, model_image = shrunk_image(raw)
                model_w, model_h = Image.open(io.BytesIO(model_image)).size
                record["screenshot"] = dict(modelWidth=model_w, modelHeight=model_h,
                    modelPatches32=math.ceil(model_w/32)*math.ceil(model_h/32), width=width,height=height,sha256=hashlib.sha256(raw).hexdigest(),
                    patches32=math.ceil(width/32)*math.ceil(height/32))
            except Exception as exc:
                record["screenshotUnavailable"] = str(exc)[:240]
        from grant_agent.proofs_manual_checks_perception import checked
        cases = []
        def observed():
            if bool(result.get("ok")) != expect_ok:
                raise ValueError(cl[-700:])
            return cl[-500:]
        try:
            checked(cases, code, "perception.private-control.delta", observed)
        finally:
            record.update(expectedOk=expect_ok, contract=cases[0])
            with output.open("a", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False)+"\n")
        return cl

    def rows(cl):
        return {key: json.loads(value) for key, value in re.findall(r"^E (u[0-9a-f]{16}) (.+)$", cl, re.M)}

    def act(key, action, value=None):
        code = f'perception.act(surface="{opt.surface}",control={key},action="{action}"'
        return step(code + (",value="+json.dumps(value) if value is not None else "")+")")

    if opt.surface in {"browser", "mods"}:
        from grant_agent.neyvia_browser import service_for
        service = service_for(root)
        server = ThreadingHTTPServer(("127.0.0.1",48826),Page)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            service.request("headless.start", {"port":48825,"allowLocalFixtures":True},owner=True)
            tab = service.request("tab.open", {"engine":"obscura","url":"http://127.0.0.1:48826/"})["tabId"]
            # Owner fixture setup grants only this newly created loopback tab.
            service.request("tab.grant", {"tabId":tab,"enabled":True},owner=True)
            if opt.surface == "mods":
                mods(root, output)
                return
            step('G: perception.until(surface="browser",text="Saved Birch Final",timeoutMs=0).matched == true')
            controls = rows(step('perception.surface(surface="browser")'))
            screenshot = lambda: Path(service.request("capture", {"tabId":tab})["path"]).read_bytes()
            by_name = {v["label"]:k for k,v in controls.items()}
            act(by_name["Project"], "type", "Birch")
            act(by_name["Kind"], "select", "Final")
            act(by_name["Save"], "click")
            step('perception.until(surface="browser",text="Saved Birch Final")')
            step(f'perception.until(surface="browser",enabled={by_name["Finish"]})')
            assert server.saved == "Birch Final"
            with output.open("a", encoding="utf-8") as file:
                file.write(json.dumps(dict(task="server", run=root.name, method="POST", path="/save",
                                           received=server.saved))+"\n")
            act(by_name["Move cursor"], "key", "ArrowRight")
            step('perception.until(surface="browser",text="Moved right")')
            approval = step(f'perception.act(surface="browser",control={by_name["Delete record"]},action="click")', expect_ok=False)
            assert "approval" in approval.lower(), approval
            step('perception.until(surface="browser",text="Deleted",timeoutMs=25)', expect_ok=False)
            step('perception.until(surface="browser",text="never saved",timeoutMs=25)', expect_ok=False)
            step('perception.act(surface="browser",control=u0000000000000000,action="click")', expect_ok=False)
            step(f'perception.act(surface="browser",control={by_name["File"]},action="drag",destination={by_name["Folder"]})')
            step('perception.until(surface="browser",text="Filed Birch.txt")')
            act(by_name["Bottom"], "scroll")
        finally:
            server.shutdown()
            server.server_close()
            if service.headless:
                service.headless.close()
    else:
        from grant_agent.neyvia_cua import service_for
        service = service_for(root)
        app = "C:/Windows/System32/charmap.exe"
        if opt.surface == "canvas":
            os.environ["NEYVIA_CUA_TEST_PROBES"] = "1"  # the launch rule admits a test program only here
            fixture = (service.native.isolation().profile_root / "PulseGateProbe.exe").resolve()
            fixture.relative_to(root)
            fixture.parent.mkdir(exist_ok=True, parents=True)
            app = str(fixture)
            compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            subprocess.run([compiler,"/nologo","/target:winexe","/out:"+app,"/r:System.Drawing.dll",
                            "/r:System.Windows.Forms.dll",REPO/"examples/perception/PulseGate.cs"],
                           cwd=root,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        session = service.new_session([app], {"chatId":client,"app":"neyvia"})
        try:
            process = service.native.launch([app],environment="agent-desktop")
            session.setdefault("_processes", []).append(process)
            for _ in range(100):
                if any(w.get("title") and w["pid"] == process.pid for w in service.windows()):
                    break
                time.sleep(.05)
            if opt.surface == "canvas":
                seen = rows(step('perception.surface(surface="window:Pulse Gate")'))
                assert any("Press 1" in row.get("label","") for row in seen.values()), seen
                assert any(row.get("label") == "visual block" for row in seen.values()), seen
                return
            step('G: perception.until(surface="window",text="Birch",timeoutMs=0).matched == true')
            step('perception.surface(surface="desktop")')
            controls = rows(step('perception.surface(surface="window")'))
            hwnd = next(w["windowId"] for w in service.windows() if w["pid"] == process.pid and w.get("title"))
            screenshot = lambda: base64.b64decode(service.native.request("capture", {"windowId":str(hwnd)})["pngBase64"])
            field = next(k for k,v in controls.items() if "type" in v["actions"] and v["role"] == "Edit")
            act(field, "type", "Birch")
            step('perception.until(surface="window",text="Birch")')
            box = next(k for k,v in controls.items() if v["role"]=="CheckBox" and "click" in v["actions"])
            act(box,"click")
            step('perception.surface(surface="app:charmap")')
            guard = service.native.request("agentDesktop")["guard"]
            for key in ("foreground_changes","new_visible_windows","injected_mouse_events","injected_keyboard_events"):
                assert guard[key] == 0, guard
            with output.open("a", encoding="utf-8") as file:
                file.write(json.dumps(dict(task="guard",run=root.name,guard=guard,app=app,pid=process.pid))+"\n")
        finally:
            service.end_session(session)
            service.shutdown()


if __name__ == "__main__":
    main()
