"""Measure the built speed-lane app, never the live install. Not a test suite.

python scripts/feel_bench.py --label before [--session neyvia:conversation_...]
Uses installed Edge headlessly, an isolated persistent profile, real HTTP and a
real native model turn. Results and screenshots stay under .agent_control/speed.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:48403"
PROMPT = "Reply with exactly: The quiet river flows past the trees. No tools are needed for this reply."

INSTRUMENT = r"""() => {
 window.feel = {frames: [], longTasks: [], firstWordsMs: null, optimisticMs:null, openedMs: null, cachedPaintMs: null, cachedPresentedMs: null, interactiveOpenMs: null};
 let last = 0;
 function frame(now) { if(last) feel.frames.push(now-last); last=now; requestAnimationFrame(frame); }
 requestAnimationFrame(frame);
 new PerformanceObserver(list => { for(const e of list.getEntries()) feel.longTasks.push({at:e.startTime, ms:e.duration}); }).observe({type:'longtask', buffered:true});
 const observe = () => {
   const messages = [...document.querySelectorAll('.nx-msg-assistant')];
   const splash = document.getElementById('neyvia-startup');
   const visible = (!splash || splash.dataset.state === 'leaving') && !document.querySelector('.nx-root.has-onboarding');
   if(splash?.dataset.cached === 'true' && splash.dataset.state !== 'leaving' && document.querySelector('#neyvia-cached-chat')?.innerText.trim() && feel.cachedPaintMs === null) {
     feel.cachedPaintMs=performance.now();
     requestAnimationFrame(()=>requestAnimationFrame(()=>{ feel.cachedPresentedMs=performance.now(); }));
   }
   if(visible && feel.interactiveOpenMs === null && messages.some(e => e.innerText.trim())) feel.interactiveOpenMs=performance.now();
   if(feel.openedMs === null && (feel.cachedPaintMs !== null || feel.interactiveOpenMs !== null)) feel.openedMs=feel.cachedPaintMs ?? feel.interactiveOpenMs;
   // A late cache reconciliation can mount an older answer with a new id.
   // Native turn ids carry their actual creation epoch: only this send's
   // future turn is evidence, never an old row newly entering the viewport.
   const fresh = feel.sentAt ? messages.find(e => {
     const match=/^chat-turn-(\d+)-/.exec(e.dataset.itemId || '');
     return match && Number(match[1]) >= Math.floor(feel.submitEpochMs) && e.querySelector('.neyvia-message-body')?.innerText.trim();
   }) : null;
   if(feel.sentAt && fresh && feel.firstWordsMs === null) { feel.firstWordsMs=performance.now()-feel.sentAt; feel.firstAnswerId=fresh.dataset.itemId; }
   if(feel.sentAt && feel.optimisticMs === null && [...document.querySelectorAll('.nx-msg-user')].some(e => !feel.userIds.includes(e.dataset.itemId))) feel.optimisticMs=performance.now()-feel.sentAt;
 };
 new MutationObserver(observe).observe(document,{subtree:true, childList:true,characterData:true,attributes:true,attributeFilter:['data-state']});
 document.addEventListener('submit', () => {
   feel.frames=[]; feel.longTasks=[]; feel.answerCount=document.querySelectorAll('.nx-msg-assistant').length;
   feel.answerIds=[...document.querySelectorAll('.nx-msg-assistant')].map(e=>e.dataset.itemId);
   feel.userIds=[...document.querySelectorAll('.nx-msg-user')].map(e=>e.dataset.itemId); feel.optimisticMs=null;
   feel.sentAt=performance.now(); feel.firstWordsMs=null;
   feel.submitEpochMs=performance.timeOrigin+feel.sentAt;
 }, true);
}"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--session", default="")
    parser.add_argument("--idle-seconds", type=int, default=60)
    parser.add_argument("--turn-seconds", type=int, default=240)
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--model", default="gpt-6.1-sol", help="Explicit Native Codex benchmark model; never changes app defaults")
    args = parser.parse_args()
    out = ROOT / ".agent_control/speed"
    out.mkdir(parents=True, exist_ok=True)
    label = "".join(c for c in args.label if c.isalnum() or c in "-_")
    result = {"label": label, "base": BASE, "width": args.width, "model": args.model, "effort": "low"}
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(out / "browser-profile"), channel="msedge", headless=True,
            viewport={"width": args.width, "height": 950})
        # No browser navigation/request may reach the live port or external sites.
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith((BASE + "/", "data:", "blob:")) else r.abort())
        context.add_init_script(f"({INSTRUMENT})();")
        page = context.pages[0]
        requests = []
        sends = []
        page.on("request", lambda r: requests.append({"at": time.monotonic(), "path": r.url.removeprefix(BASE), "method": r.method,
            "command": (r.post_data_json or {}).get("command") if r.url.endswith("/api/backend") else None}))
        def finished(request):
            if request.url.endswith('/api/backend') and (request.post_data_json or {}).get('command') == 'connected_session_send_command':
                response = request.response()
                body = response.json() if response and response.ok else {}
                sends.append({"timing": request.timing, "options": request.post_data_json.get('payload', {}).get('options'),
                    "run": body.get('data', body)})
        page.on('requestfinished', finished)

        def call(command, payload):
            response = context.request.post(BASE + "/api/backend", data={"command": command, "payload": payload}, timeout=120000)
            data = response.json()
            if not response.ok or data.get("ok") is False:
                raise RuntimeError(f"{command}: HTTP {response.status}: {data.get('error')}")
            return data.get("data", data)

        auth = context.request.post(BASE + "/api/auth/local-session", data={})
        if not auth.ok:
            raise RuntimeError(f"Scratch local authentication: HTTP {auth.status}")
        call("onboarding_save_command", {"dismissed": True})
        page.goto(BASE + "/control", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        if page.get_by_role("button", name="Skip setup").count():
            page.get_by_role("button", name="Skip setup").click()
        sid = args.session
        if not sid:
            run = call("connected_session_new_command", {"app": "neyvia", "cwd": str(ROOT), "message": PROMPT,
                "requestId": "feel-" + uuid.uuid4().hex, "options": {"model": args.model, "effort": "low", "permissionMode": "read-only"}})
            result["seedRun"] = run
            sid = run.get("sessionId", "")
            cursor = 0
            deadline = time.monotonic() + args.turn_seconds
            while not sid and time.monotonic() < deadline:
                found = call("connected_events_poll_command", {"cursor": cursor, "waitSeconds": 1})
                cursor = found.get("cursor", cursor)
                for event in found.get("events", []):
                    if event.get("runId") == run["runId"]:
                        sid = event.get("sessionId", "") or (event.get("run") or {}).get("sessionId", "")
                # The durable scratch run remains inspectable even if a
                # cursor resync crossed its initial session-created event.
                if not sid:
                    with sqlite3.connect(ROOT / ".agent_control/connected_chats.sqlite3") as db:
                        for (raw,) in db.execute("SELECT data FROM connected_session_runs WHERE run_id = ?", (run["runId"],)):
                            sid = json.loads(raw).get("sessionId", "")
                if not sid:
                    page.wait_for_timeout(200)
        if not sid:
            raise RuntimeError("No real session was created")
        result["sessionId"] = sid
        page.evaluate("({id,model}) => localStorage.setItem('nx.choice.'+id,JSON.stringify({model:'neyvia-agent|openai-codex|'+model,effort:'low',permission:'read-only'}))", {"id": sid, "model": args.model})
        page.goto(BASE + "/control?chat=" + sid, wait_until="domcontentloaded")
        page.wait_for_selector(".nx-msg-assistant", timeout=args.turn_seconds * 1000)
        page.wait_for_timeout(2500)  # allow the last-page cache to persist
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("Number.isFinite(window.feel?.openedMs)", timeout=120000)
        result["openMs"] = page.evaluate("feel.openedMs")
        result["cachedPaintMs"] = page.evaluate("feel.cachedPaintMs")
        page.screenshot(path=str(out / f"{label}-first-paint.png"))
        result["cachedPresentedMs"] = page.evaluate("feel.cachedPresentedMs")
        result["navigation"] = page.evaluate("performance.getEntriesByType('navigation').map(n=>({responseStart:n.responseStart,responseEnd:n.responseEnd,domInteractive:n.domInteractive}))")
        page.wait_for_function("Number.isFinite(feel.interactiveOpenMs)", timeout=120000)
        result["interactiveOpenMs"] = page.evaluate("feel.interactiveOpenMs")
        page.wait_for_timeout(3000)
        page.screenshot(path=str(out / f"{label}-open.png"))
        idle_start = time.monotonic()
        page.wait_for_timeout(args.idle_seconds * 1000)
        idle = [r for r in requests if r["at"] >= idle_start]
        result["idle"] = {"seconds": args.idle_seconds, "requests": len(idle), "perMinute": len(idle) * 60 / args.idle_seconds,
            "paths": [{k: v for k, v in r.items() if k != "at"} for r in idle]}
        (out / f"{label}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        # A real send from the rendered composer, not an API-only timing.
        composer = page.locator("textarea").first
        composer.fill(PROMPT)
        page.wait_for_function("document.querySelector('button.nx-send') && !document.querySelector('button.nx-send').disabled", timeout=120000)
        page.get_by_role("button", name="Send", exact=True).click()
        page.screenshot(path=str(out / f"{label}-starting.png"))
        try:
            page.wait_for_function("feel.firstWordsMs !== null", timeout=args.turn_seconds * 1000)
        except Exception as exc:
            result["turnError"] = str(exc).splitlines()[0]
        page.wait_for_timeout(1500)
        result["stream"] = page.evaluate("() => ({submitEpochMs:feel.submitEpochMs, optimisticMs:feel.optimisticMs, firstWordsMs:feel.firstWordsMs, firstAnswerId:feel.firstAnswerId, frames:feel.frames, longTasks:feel.longTasks, text:document.querySelector('.nx-thread')?.innerText?.slice(-2000)})")
        frames = sorted(result["stream"].pop("frames"))
        result["stream"]["frameTiming"] = {"count": len(frames), "maxMs": max(frames, default=0),
            "p95Ms": frames[int(len(frames)*.95)] if frames else None, "over50Ms": sum(x > 50 for x in frames)}
        page.screenshot(path=str(out / f"{label}-reply.png"))
        result["build"] = context.request.get(BASE + "/desktop-entry.json").json()
        result["sendRequests"] = sends
        result["latest"] = call("connected_session_read_command", {"id": sid, "runOnly": True})
        target_run = (sends[-1].get('run') or {}).get('runId') if sends else None
        for _ in range(args.turn_seconds * 4):
            latest_run = result["latest"].get("run") or {}
            if target_run and latest_run.get('runId') == target_run and latest_run.get("state") not in {"queued", "running"}:
                break
            page.wait_for_timeout(250)
            result["latest"] = call("connected_session_read_command", {"id": sid, "runOnly": True})
        result["targetRunId"] = target_run
        receipts = ROOT / '.agent_control/neyvia_agent/receipts'
        for path in sorted(receipts.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.stat().st_mtime * 1000 < result['stream']['submitEpochMs']:
                break
            native = json.loads(path.read_text(encoding='utf-8'))
            if native.get('sessionId') == sid.rsplit(':', 1)[-1]:
                result['nativeReceipt'] = {'path': str(path.relative_to(ROOT)), **{key: native.get(key) for key in (
                    'model', 'sessionId', 'externalRuntimeSessionId', 'preparedMemoryGeneration', 'transportTiming', 'reasoningResolution')}}
                break
        latest_run = result['latest'].get('run') or {}
        if not target_run or latest_run.get('runId') != target_run or latest_run.get('state') != 'completed':
            result['verificationError'] = 'The exact acknowledged model run did not complete.'
        elif not result['stream'].get('firstWordsMs') or result.get('nativeReceipt', {}).get('model') != args.model:
            result['verificationError'] = 'New visible words and the exact requested Native model were not both proven.'
        warm = ROOT / '.agent_control/neyvia_agent/warm-sessions.json'
        if warm.exists():
            result["warmProcesses"] = json.loads(warm.read_text())
        context.close()
    target = out / f"{label}.json"
    target.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({"receipt": str(target), "sessionId": sid, "openMs": result["openMs"], "idlePerMinute": result["idle"]["perMinute"], "stream": result["stream"]}, indent=2))
    if result.get('verificationError'):
        raise SystemExit(result['verificationError'])


if __name__ == "__main__":
    main()
