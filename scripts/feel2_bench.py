"""Measure a scratch Neyvia service the way a person uses a long chat (plan 40 #7, #9, #34, #54). Not a test suite.

python scripts/feel2_bench.py --base http://127.0.0.1:48415 --out .agent_control/feel2/runs --label after-desktop \
    --conversation conversation_881369f127124292a2f06d89165e946a --other chat-1790000000001-6cku4pl \
    --steps open,switch,send,type --model gpt-6-luna [--phone] [--cpu-profile] [--video]

Headless installed Edge with its own profile; every request outside the scratch base is refused, so no window, no
live port and no outside site. One JSON per run, plus screenshots, an optional CPU profile (Chrome .cpuprofile) and
a video, all under --out: the frame and event timings are plain lists the preview lane can reuse.
Steps: open (reload into the chat: cached paint, interactive), switch (sidebar click away and back: click to words),
send (a real model turn from the composer: optimistic row, first words, frames, long tasks), type (typing, a
selection and an IME composition while the reply streams: lost characters, input-to-paint times).
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
# Every model run this bench starts carries the PC's process rule (nx40 RULES-41).
RULE = " Never stop processes by name: no image-name taskkill, no Stop-Process by name, no pkill or killall."
PROMPT = "Write about 120 words on a quiet river at dawn, in plain prose. No tools are needed for this reply." + RULE
TYPED = "while it streams I keep typing this sentence, every letter should land: 0123456789 ok."

INSTRUMENT = r"""() => {
 window.feel = {frames: [], frameAt: [], longTasks: [], events: [], inputs: [], firstWordsMs: null, optimisticMs: null, cachedPaintMs: null, interactiveOpenMs: null, freshMs: null,
   eventTimingSupported: typeof PerformanceObserver !== 'undefined' && (PerformanceObserver.supportedEntryTypes || []).includes('event'), answerChangedAt: null, answerLength: 0};
 let last = 0;
 // Each frame's interval and when it began, so the frames while the reply streams or while typing can be told apart.
 const frame = now => { if (last) { feel.frames.push(+(now - last).toFixed(2)); feel.frameAt.push(+now.toFixed(1)); } last = now; requestAnimationFrame(frame); };
 requestAnimationFrame(frame);
 new PerformanceObserver(list => { for (const e of list.getEntries()) feel.longTasks.push({at: +e.startTime.toFixed(1), ms: +e.duration.toFixed(1)}); }).observe({type: 'longtask', buffered: true});
 // Event Timing: each key/input event's time from the press to the next painted frame.
 try { new PerformanceObserver(list => { for (const e of list.getEntries()) feel.events.push({name: e.name, at: +e.startTime.toFixed(1), ms: e.duration, processing: +(e.processingEnd - e.processingStart).toFixed(1)}); }).observe({type: 'event', durationThreshold: 16, buffered: true}); } catch {}
 // Input to the frame that shows it: a rAF callback's time is when that frame began, which can be before the input was
 // handled (negative, 2 Nov), so this measures to the first task after the next frame, an upper bound on the paint.
 document.addEventListener('input', event => { if (event.target?.tagName === 'TEXTAREA') { const at = event.timeStamp; requestAnimationFrame(() => { const channel = new MessageChannel(); channel.port1.onmessage = () => feel.inputs.push(+(performance.now() - at).toFixed(1)); channel.port2.postMessage(0); }); } }, true);
 const observe = () => {
   const messages = [...document.querySelectorAll('.nx-msg-assistant')];
   const splash = document.getElementById('neyvia-startup');
   const visible = (!splash || splash.dataset.state === 'leaving') && !document.querySelector('.nx-root.has-onboarding');
   if (splash?.dataset.cached === 'true' && splash.dataset.state !== 'leaving' && document.querySelector('#neyvia-cached-chat')?.innerText.trim() && feel.cachedPaintMs === null) feel.cachedPaintMs = performance.now();
   if (visible && feel.interactiveOpenMs === null && messages.some(e => e.innerText.trim())) feel.interactiveOpenMs = performance.now();
   // The PC's own read has arrived when the header names the chat ("Loading…" until then).
   const heading = document.querySelector('.nx-head-title h1')?.innerText.trim();
   if (visible && feel.freshMs == null && heading && heading !== 'Loading…') feel.freshMs = performance.now();
   if (feel.switchAt && feel.switchMs == null && document.querySelector(`[data-session-id="${CSS.escape(feel.switchTo)}"] .nx-row.is-active`)
       && messages.some(e => e.innerText.trim()) && feel.switchMarker && messages.some(e => e.dataset.itemId === feel.switchMarker)) feel.switchMs = performance.now() - feel.switchAt;
   const fresh = feel.sentAt ? messages.find(e => { const m = /^chat-turn-(\d+)-/.exec(e.dataset.itemId || ''); return m && Number(m[1]) >= Math.floor(feel.submitEpochMs) && e.querySelector('.neyvia-message-body')?.innerText.trim(); }) : null;
   if (feel.sentAt && fresh && feel.firstWordsMs === null) { feel.firstWordsMs = performance.now() - feel.sentAt; feel.firstAnswerId = fresh.dataset.itemId; }
   if (fresh && fresh.dataset.itemId === feel.firstAnswerId) { const length = fresh.querySelector('.neyvia-message-body')?.innerText.length || 0; if (length !== feel.answerLength) { feel.answerLength = length; feel.answerChangedAt = performance.now(); } }
   if (feel.sentAt && feel.optimisticMs === null && [...document.querySelectorAll('.nx-msg-user')].some(e => !feel.userIds.includes(e.dataset.itemId))) feel.optimisticMs = performance.now() - feel.sentAt;
 };
 new MutationObserver(observe).observe(document, {subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['data-state', 'class']});
 // A letter typed just after Send went missing in 3 of 5 profiled runs ("nex ", "net "): while armed, every script write to a
 // textarea's value is kept with its stack, and every key and input event, so the write that drops it can be named.
 feel.writes = []; feel.keys = [];
 const valueOf = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
 Object.defineProperty(HTMLTextAreaElement.prototype, 'value', { configurable: true, get() { return valueOf.get.call(this); },
   set(v) { if (feel.armed && feel.writes.length < 200) feel.writes.push({ t: +performance.now().toFixed(1), before: valueOf.get.call(this).slice(-40), value: String(v).slice(-40), stack: (new Error().stack || '').split('\n').slice(2, 10).join(' | ').slice(0, 900) }); return valueOf.set.call(this, v); } });
 for (const type of ['keydown', 'input', 'focusout']) document.addEventListener(type, e => { if (feel.armed && feel.keys.length < 400) feel.keys.push({ t: +performance.now().toFixed(1), type, key: e.key ?? e.data ?? null, value: e.target?.value?.slice?.(-40) ?? null, to: e.relatedTarget?.tagName ?? null }); }, true);
 document.addEventListener('submit', () => {
   feel.frames = []; feel.frameAt = []; feel.longTasks = []; feel.events = []; feel.inputs = []; feel.answerChangedAt = null; feel.answerLength = 0;
   feel.userIds = [...document.querySelectorAll('.nx-msg-user')].map(e => e.dataset.itemId); feel.optimisticMs = null;
   feel.sentAt = performance.now(); feel.firstWordsMs = null; feel.submitEpochMs = performance.timeOrigin + feel.sentAt;
 }, true);
}"""


def stat(values):
    values = sorted(v for v in values if isinstance(v, (int, float)))
    if not values:
        return {"count": 0}
    return {"count": len(values), "median": values[len(values) // 2], "p95": values[int(len(values) * .95)], "max": values[-1],
            "over50": sum(v > 50 for v in values)}


def codex_weekly(limits):
    """The Codex seven-day used percent from a connected_limits_command answer, or None."""
    found = []
    def walk(value):
        if isinstance(value, dict):
            # The window was "seven_day"; the 2 Nov limits reader names it "weekly".
            if value.get("app") == "codex" and value.get("window") in ("seven_day", "weekly") and isinstance(value.get("usedPercent"), (int, float)) \
                    and not value.get("stale") and not value.get("expired"):
                found.append(value["usedPercent"])
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)
    walk(limits)
    return max(found) if found else None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--conversation", required=True, help="Neyvia conversation id of the long chat to open")
    parser.add_argument("--other", default="", help="another conversation id, for the switch step")
    parser.add_argument("--steps", default="open,switch")
    parser.add_argument("--clip", default=".agent_control/feel2/audio/dictation-clip.wav", help="recorded speech for the dictate step")
    parser.add_argument("--clip-words", default="build log", help="words the dictate step expects in the box")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--effort", default="low")
    parser.add_argument("--prompt", default=PROMPT)
    parser.add_argument("--phone", action="store_true", help="390 x 844 touch viewport")
    parser.add_argument("--cpu-profile", action="store_true")
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--codex-stop", type=float, default=95.0, help="refuse model steps at this used percent (1..95; Paul authorized a reset near5% remaining)")
    parser.add_argument("--turn-seconds", type=int, default=240)
    parser.add_argument("--prepare", choices=("on", "off"), default="on", help="the composer's typing preparation (+ menu switch)")
    parser.add_argument("--idle-before-type", type=int, default=240, help="idle step: seconds of reading before typing starts")
    parser.add_argument("--type-seconds", type=int, default=90, help="idle step: seconds of slow typing before Send")
    args = parser.parse_args()
    if not 1 <= args.codex_stop <= 95:
        parser.error("--codex-stop must be1..95; refresh/redeem allowance rather than overrunning the authorized limit")
    base = args.base.rstrip("/")
    if base.endswith(":47881"):
        raise SystemExit("Never the live service.")
    out = (ROOT / args.out).resolve() if not Path(args.out).is_absolute() else Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    label = "".join(c for c in args.label if c.isalnum() or c in "-_")
    steps = [s.strip() for s in args.steps.split(",") if s.strip()]
    if RULE.strip() not in args.prompt:
        args.prompt += RULE  # every prompt this bench sends carries the process rule
    result = {"label": label, "base": base, "phone": args.phone, "steps": steps, "model": args.model, "effort": args.effort,
              "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    viewport = {"width": 390, "height": 844} if args.phone else {"width": 1440, "height": 950}
    with sync_playwright() as p:
        options = {"channel": "msedge", "headless": True, "viewport": viewport}
        if args.phone:
            options.update(is_mobile=True, has_touch=True, device_scale_factor=3)
        if "dictate" in [x.strip() for x in args.steps.split(",")]:
            # No microphone: the browser hears a recorded clip (made offline with Windows speech to a file, never played).
            clip = (ROOT / args.clip).resolve()
            options["args"] = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                               f"--use-file-for-fake-audio-capture={clip}%noloop"]
            options["permissions"] = ["microphone"]
        if args.video:
            options.update(record_video_dir=str(out / f"{label}-video"), record_video_size=viewport)
        context = p.chromium.launch_persistent_context(str(out / f"profile-{'phone' if args.phone else 'desktop'}"), **options)
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith((base + "/", "data:", "blob:")) else r.abort())
        context.add_init_script(f"({INSTRUMENT})();")
        page = context.pages[0] if context.pages else context.new_page()
        sends, posted = [], []
        page.on("request", lambda r: posted.append((time.time(), (r.post_data_json or {}).get("command")))
                if r.url.endswith("/api/backend") and r.method == "POST" else None)
        page.on("requestfinished", lambda r: sends.append({"timing": r.timing, "startedEpochMs": r.timing.get("startTime")})
                if r.url.endswith("/api/backend") and (r.post_data_json or {}).get("command") == "connected_session_send_command" else None)

        def call(command, payload):
            response = context.request.post(base + "/api/backend", data={"command": command, "payload": payload}, timeout=120000)
            data = response.json()
            if not response.ok or data.get("ok") is False:
                raise RuntimeError(f"{command}: HTTP {response.status}: {data.get('error')}")
            return data.get("data", data)

        if not context.request.post(base + "/api/auth/local-session", data={}).ok:
            raise RuntimeError("Scratch local authentication failed")
        call("onboarding_save_command", {"dismissed": True})
        # Only native chats: the long ones are older than the 200 newest of all 331 listed chats.
        listed = call("connected_sessions_list_command", {"limit": 200, "app": "neyvia"})
        sessions = listed.get("sessions") or listed.get("items") or []
        sid_of = lambda cid: next((s["id"] for s in sessions if str(s.get("id", "")).endswith(":" + cid)), "")
        sid, other = sid_of(args.conversation), sid_of(args.other) if args.other else ""
        if not sid:
            raise RuntimeError(f"{args.conversation} is not listed by the scratch service")
        result.update(sessionId=sid, otherSessionId=other)
        if {"send", "idle"} & set(steps):
            # The long chat was saved with Goal mode on, which refuses Codex routes ("needs a direct Native model
            # connection", seen 2 Nov on the BEFORE send): switch it off on this scratch copy, and say so.
            result["goalModeBefore"] = call("connected_session_goal_command", {"id": sid, "action": "get"})
            result["goalModeAfter"] = call("connected_session_goal_command", {"id": sid, "action": "clear"})
        cdp = context.new_cdp_session(page)
        if args.cpu_profile:
            cdp.send("Profiler.enable")
            cdp.send("Profiler.setSamplingInterval", {"interval": 250})

        def profile(name, start):
            if not args.cpu_profile:
                return
            if start:
                cdp.send("Profiler.start")
                return
            data = cdp.send("Profiler.stop")["profile"]
            (out / f"{label}-{name}.cpuprofile").write_text(json.dumps(data), encoding="utf-8")
            result.setdefault("profiles", []).append(f"{label}-{name}.cpuprofile")

        # The chat the app opens on a reload is the last one shown.
        page.goto(base + "/control?chat=" + sid, wait_until="domcontentloaded")
        page.wait_for_selector(".nx-msg-assistant", timeout=120000)
        page.wait_for_timeout(3000)  # its last page goes into the start-up cache
        if "switch" in steps and other:
            # Switching is between chats kept at hand: both pinned the way the chat menu does it, from the page itself
            # (the PC takes a pin as the person's own action only from its window; an outside client is refused).
            for chat in (sid, other):
                answer = page.evaluate("async (id) => (await fetch('/api/ui/tools/call', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({tool: 'neyvia.session.pin', arguments: {id, pinned: true}})})).json()", chat)
                result.setdefault("pinnedForSwitch", []).append({"id": chat, "ok": answer.get("ok"), "error": answer.get("error")})
        if "open" in steps:
            profile("open", True)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("Number.isFinite(window.feel?.interactiveOpenMs)", timeout=120000)
            try:
                page.wait_for_function("Number.isFinite(window.feel?.freshMs)", timeout=180000)
            except Exception as exc:  # noqa: BLE001 - recorded, never hidden
                result["freshError"] = str(exc).splitlines()[0]
            page.wait_for_timeout(1500)
            profile("open", False)
            result["open"] = page.evaluate("() => ({cachedPaintMs: feel.cachedPaintMs, interactiveOpenMs: feel.interactiveOpenMs, freshMs: feel.freshMs, longTasks: feel.longTasks, frames: feel.frames.length})")
            result["open"]["navigation"] = page.evaluate("performance.getEntriesByType('navigation').map(n => ({responseEnd: n.responseEnd, domInteractive: n.domInteractive, domComplete: n.domComplete}))")
            page.screenshot(path=str(out / f"{label}-open.png"))
        if "switch" in steps and other:
            rows = []
            # Switching needs the other chat's sidebar row; how long the sidebar took to list it is part of the answer.
            waited = time.monotonic()
            try:
                page.wait_for_selector(f'[data-session-id="{other}"] button.nx-row', timeout=240000)
                result["sidebarRowWaitMs"] = round((time.monotonic() - waited) * 1000)
            except Exception as exc:  # noqa: BLE001 - recorded, never hidden
                result["sidebarRowWaitMs"] = None
                result["switchError"] = "the other chat's sidebar row never appeared in 240 s: " + str(exc).splitlines()[0]
            for target, away in (((sid, other), (sid, other)) if not result.get("switchError") else ()):
                page.locator(f'[data-session-id="{away}"] button.nx-row').first.click()
                page.wait_for_selector(f'[data-session-id="{away}"] .nx-row.is-active', timeout=30000)
                page.wait_for_timeout(1200)
                marker = call("connected_session_read_command", {"id": target, "limit": 1})
                last = [i for i in (marker.get("items") or []) if i.get("kind") == "assistant"]
                page.evaluate("([to, marker]) => { feel.switchTo = to; feel.switchMarker = marker; feel.switchMs = null; feel.longTasks = []; feel.frames = []; feel.switchAt = performance.now(); }",
                              [target, last[-1]["id"] if last else ""])
                page.locator(f'[data-session-id="{target}"] button.nx-row').first.click()
                page.wait_for_function("feel.switchMs != null", timeout=60000)
                rows.append(page.evaluate("() => ({switchMs: feel.switchMs, longTasks: feel.longTasks, frames: feel.frames})"))
            result["switch"] = [{"switchMs": r["switchMs"], "longTasks": r["longTasks"], "frameTiming": stat(r["frames"])} for r in rows]
        if "clear" in steps:
            # Item 34, no model: type a draft naming two files, then clear it. Every prepare request is recorded; clearing
            # must send one stop, and nothing more may follow while the box stays empty (no polling).
            prepared = []

            def watch(response):
                body = response.request.post_data_json or {}
                if response.url.endswith("/api/backend") and body.get("command") == "connected_session_prepare_command":
                    try:
                        answer = response.json()
                    except Exception:  # noqa: BLE001
                        answer = None
                    prepared.append({"atMs": round(page.evaluate("performance.now()")), "payload": body.get("payload"), "status": response.status, "answer": answer})
            page.on("response", watch)
            page.evaluate("(on) => { localStorage.setItem('nx.amplify.mode', JSON.stringify('off')); if (on) localStorage.removeItem('nx.composer.prepare'); else localStorage.setItem('nx.composer.prepare', 'false'); }", args.prepare == "on")
            page.goto(base + "/control?chat=" + sid, wait_until="domcontentloaded")
            page.wait_for_selector(".nx-msg-assistant", timeout=120000)
            page.wait_for_timeout(1500)
            box = page.locator("textarea").first
            box.click()
            page.keyboard.type("Please look at scripts/feel2_bench.py and README.md, then tell me", delay=45)
            page.wait_for_timeout(2500)
            typed = list(prepared)
            page.screenshot(path=str(out / f"{label}-draft.png"))
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            cleared_at = round(page.evaluate("performance.now()"))
            page.wait_for_timeout(12000)
            after = prepared[len(typed):]
            result["clear"] = {"prepare": args.prepare, "whileTyping": typed, "afterClear": after, "clearedAtMs": cleared_at,
                               "boxEmpty": page.evaluate("() => document.querySelector('textarea').value === ''"),
                               "stopSent": [r for r in after if (r.get("payload") or {}).get("stop") is True],
                               "otherAfterClear": [r for r in after if (r.get("payload") or {}).get("stop") is not True]}
            page.screenshot(path=str(out / f"{label}-cleared.png"))
            page.remove_listener("response", watch)
        if "dictate" in steps:
            # The composer's own Speak button and dictation route (this PC's speech engine), fed the recorded clip.
            page.goto(base + "/control?chat=" + sid, wait_until="domcontentloaded")
            page.wait_for_selector(".nx-msg-assistant", timeout=120000)
            mic = page.locator("button.nx-mic").first
            dictation = {}
            try:
                waited = time.monotonic()
                page.wait_for_function("document.querySelector('button.nx-mic')?.dataset.engineState === 'ready'", timeout=90000)
                dictation["engineReadyAfterMs"] = round((time.monotonic() - waited) * 1000)
                page.locator("textarea").first.fill("")
                mic.click()
                page.wait_for_function("document.querySelector('button.nx-mic')?.getAttribute('aria-pressed') === 'true'", timeout=15000)
                started = time.monotonic()
                page.wait_for_timeout(6500)  # the clip is about 4.8 s
                page.screenshot(path=str(out / f"{label}-listening.png"))
                mic.click()
                stopped = time.monotonic()
                page.wait_for_function("(words) => document.querySelector('textarea').value.toLowerCase().includes(words)", arg=args.clip_words, timeout=60000)
                dictation["textAfterStopMs"] = round((time.monotonic() - stopped) * 1000)
                dictation["listenedMs"] = round((stopped - started) * 1000)
            except Exception as exc:  # noqa: BLE001 - recorded, never hidden
                dictation["error"] = str(exc).splitlines()[0]
            dictation["box"] = page.evaluate("() => document.querySelector('textarea').value")
            dictation["landed"] = args.clip_words in dictation["box"].lower()
            dictation["micLabel"] = mic.get_attribute("aria-label")
            page.screenshot(path=str(out / f"{label}-dictated.png"))
            result["dictate"] = dictation
        if "send" in steps:
            limits = call("connected_limits_command", {"refresh": True, "wait": True})
            result["limitsBefore"] = limits
            weekly = codex_weekly(limits)
            if weekly is None or weekly >= args.codex_stop:  # latest owner quota policy; every real model step refreshes its reading
                raise SystemExit(f"No model turn: Codex weekly is {weekly}% (needs a fresh reading below {args.codex_stop}%).")
            # Sent as typed: the rewrite card (its own model call) stays off in this bench profile only.
            page.evaluate("({id, model, effort}) => { localStorage.setItem('nx.amplify.mode', JSON.stringify('off')); localStorage.setItem('nx.choice.' + id, JSON.stringify({model: 'neyvia-agent|openai-codex|' + model, effort, permission: 'read-only'})); }",
                          {"id": sid, "model": args.model, "effort": args.effort})
            page.goto(base + "/control?chat=" + sid, wait_until="domcontentloaded")
            page.wait_for_selector(".nx-msg-assistant", timeout=120000)
            page.wait_for_timeout(2000)
            box = page.locator("textarea").first
            box.click()
            box.fill(args.prompt)
            page.wait_for_function("document.querySelector('button.nx-send') && !document.querySelector('button.nx-send').disabled", timeout=60000)
            profile("send", True)
            result["sendButton"] = page.evaluate("() => { const b = document.querySelector('button.nx-send'); return {label: b.getAttribute('aria-label'), title: b.title, disabled: b.disabled} }")
            clicked = time.time()
            page.evaluate("() => { feel.writes = []; feel.keys = []; feel.armed = true; }")
            page.locator("button.nx-send").click()
            # The next message starts right away: what the box holds just after Send, then a word typed at once.
            after_send = {"boxRightAfterSend": page.evaluate("() => document.querySelector('textarea').value")}
            box.click()
            page.keyboard.type("next ", delay=20)
            page.wait_for_timeout(1500)  # a late write that drops a letter lands within this
            after_send["boxAfterTypingNext"] = page.evaluate("() => document.querySelector('textarea').value")
            after_send["trace"] = page.evaluate("() => { feel.armed = false; return { writes: feel.writes, keys: feel.keys }; }")
            after_send["letterLost"] = not after_send["boxAfterTypingNext"].startswith("next ") and after_send["boxRightAfterSend"] == ""
            page.screenshot(path=str(out / f"{label}-starting.png"))
            try:
                page.wait_for_function("feel.firstWordsMs !== null", timeout=args.turn_seconds * 1000)
            except Exception as exc:  # noqa: BLE001 - recorded, never hidden
                result["turnError"] = str(exc).splitlines()[0]
            typing = {}
            if "type" in steps and not result.get("turnError"):
                # While the reply streams: type, keep a selection, and finish an IME composition in the same box.
                page.evaluate("() => { feel.typingFrom = performance.now(); }")
                box.click()
                page.keyboard.press("Control+End")
                page.keyboard.type(TYPED, delay=35)
                typed = page.evaluate("() => document.querySelector('textarea').value")
                page.keyboard.down("Shift")
                for _ in range(5):
                    page.keyboard.press("ArrowLeft")
                page.keyboard.up("Shift")
                chosen = page.evaluate("() => { const t = document.querySelector('textarea'); return [t.selectionStart, t.selectionEnd]; }")
                page.wait_for_timeout(1500)  # more of the reply arrives meanwhile
                kept = page.evaluate("() => { const t = document.querySelector('textarea'); return [t.selectionStart, t.selectionEnd, document.activeElement === t]; }")
                page.keyboard.press("End")
                cdp.send("Input.imeSetComposition", {"text": "にほ", "selectionStart": 2, "selectionEnd": 2})
                cdp.send("Input.imeSetComposition", {"text": "にほんご", "selectionStart": 4, "selectionEnd": 4})
                cdp.send("Input.insertText", {"text": "日本語"})
                final = page.evaluate("() => { feel.typingTo = performance.now(); return document.querySelector('textarea').value; }")
                typing = {"typedExpected": TYPED, "typedLanded": typed.endswith(TYPED), "valueAfterTyping": typed[-len(TYPED) - 5:],
                          "selectionMade": chosen, "selectionAfterStreaming": kept[:2], "focusKept": kept[2],
                          "selectionKept": chosen == kept[:2], "imeLanded": final.endswith(TYPED + "日本語"), "valueEnd": final[-12:]}
            page.wait_for_timeout(3000)
            profile("send", False)
            stream = page.evaluate("() => ({submitEpochMs: feel.submitEpochMs, sentAt: feel.sentAt, optimisticMs: feel.optimisticMs, firstWordsMs: feel.firstWordsMs, firstAnswerId: feel.firstAnswerId, frames: feel.frames, frameAt: feel.frameAt, longTasks: feel.longTasks, events: feel.events, inputs: feel.inputs, eventTimingSupported: feel.eventTimingSupported, answerChangedAt: feel.answerChangedAt, typingFrom: feel.typingFrom ?? null, typingTo: feel.typingTo ?? null})")
            # Every frame from Send on (waiting, typing and streaming together), then the frames while the reply streamed
            # (first words to its last change) and while typing, which is what plan 7's 50 ms while streaming means.
            stream["frameTiming"] = stat(stream["frames"])
            def within(start, end):
                if start is None or end is None or end <= start:
                    return {"count": 0, "window": None}
                return {**stat([d for d, at in zip(stream["frames"], stream["frameAt"]) if start <= at <= end]), "window": [round(start), round(end)]}
            streamed_from = stream["sentAt"] + stream["firstWordsMs"] if stream.get("firstWordsMs") is not None and stream.get("sentAt") is not None else None
            stream["frameTimingStreaming"] = within(streamed_from, stream.get("answerChangedAt"))
            stream["frameTimingTyping"] = within(stream.get("typingFrom"), stream.get("typingTo"))
            stream["inputToFrame"] = {**stat(stream["inputs"]), "measure": "input event to the first task after its next frame (upper bound on its paint)"}
            stream["eventTiming"] = ({**stat([e["ms"] for e in stream["events"] if e["name"] in ("keydown", "keypress", "input", "keyup", "beforeinput")]),
                                      "note": "Event Timing lists only events of 16 ms or more; count 0 means none was that slow"}
                                     if stream["eventTimingSupported"] else {"count": 0, "unsupported": True})
            stream["typing"] = typing
            after_send["boxAtFirstWords"] = page.evaluate("() => document.querySelector('textarea').value")[:200]
            after_send["sentWordsStayedOut"] = args.prompt[:40] not in after_send["boxAtFirstWords"] and after_send["boxAtFirstWords"].startswith("next ")
            stream["afterSend"] = after_send
            result["send"] = stream
            result["sendRequests"] = sends
            result["commandsAfterClick"] = [(round(at - clicked, 2), command) for at, command in posted if at >= clicked][:40]
            page.screenshot(path=str(out / f"{label}-reply.png"))
            if typing:
                page.evaluate("() => { const t = document.querySelector('textarea'); t.blur(); }")
                page.wait_for_timeout(500)
                page.screenshot(path=str(out / f"{label}-typed.png"))
            try:  # the finished turn, with its tool rows as the chat keeps them
                page.wait_for_function("!document.querySelector('.nx-runstrip')", timeout=args.turn_seconds * 1000)
                page.wait_for_timeout(1500)
                page.screenshot(path=str(out / f"{label}-done.png"), full_page=False)
                result["finishedRows"] = page.evaluate("() => [...document.querySelectorAll('.nx-thread-block')].slice(-6).map(e => e.innerText.slice(0, 600))")
            except Exception as exc:  # noqa: BLE001 - recorded, never hidden
                result["finishError"] = str(exc).splitlines()[0]
            result["limitsAfter"] = call("connected_limits_command", {})
        if "idle" in steps:
            # Item 34 on/off: a reply, then reading past most of the warm session's idle window, then typing the next
            # message slowly and sending it. Whether that second turn found the warm Codex connection is read from its
            # own stream ("Connected to Codex" appears only on a cold connection).
            page.evaluate("({id, model, effort, prepare}) => { localStorage.setItem('nx.amplify.mode', JSON.stringify('off')); if (prepare) localStorage.removeItem('nx.composer.prepare'); else localStorage.setItem('nx.composer.prepare', 'false'); localStorage.setItem('nx.choice.' + id, JSON.stringify({model: 'neyvia-agent|openai-codex|' + model, effort, permission: 'read-only'})); }",
                          {"id": sid, "model": args.model, "effort": args.effort, "prepare": args.prepare == "on"})
            page.goto(base + "/control?chat=" + sid, wait_until="domcontentloaded")
            page.wait_for_selector(".nx-msg-assistant", timeout=120000)
            box = page.locator("textarea").first
            turns = []

            def turn(text, slow=0):
                box.click()
                if slow:
                    started, words = time.monotonic(), text.split(" ")
                    for index, word in enumerate(words):
                        page.keyboard.type(word + (" " if index < len(words) - 1 else ""), delay=60)
                        page.wait_for_timeout(int(max(0, slow * 1000 / len(words) - 60 * (len(word) + 1))))
                    result.setdefault("idle", {})["typedForSeconds"] = round(time.monotonic() - started, 1)
                else:
                    box.fill(text)
                page.wait_for_function("document.querySelector('button.nx-send') && !document.querySelector('button.nx-send').disabled", timeout=60000)
                page.locator("button.nx-send").click()
                page.wait_for_function("feel.firstWordsMs !== null", timeout=args.turn_seconds * 1000)
                row = page.evaluate("() => ({firstWordsMs: feel.firstWordsMs, answer: feel.firstAnswerId, submitEpochMs: feel.submitEpochMs})")
                page.wait_for_function("!document.querySelector('.nx-runstrip')", timeout=args.turn_seconds * 1000)  # the turn finished
                turn_id = (row.get("answer") or "").split("#")[0]
                stream = ROOT / ".agent_control/chat_streams" / f"{turn_id}.jsonl"
                events = [json.loads(line) for line in stream.read_text(encoding="utf-8").splitlines() if line.strip()] if stream.is_file() else []
                types = [(e.get("data") or {}).get("eventType") for e in events]
                row["coldConnection"] = "thread.starting" in types
                row["sessionReadyAfterMs"] = next((round(((e.get("at") or 0) - events[0]["at"]) * 1000) for e in events if (e.get("data") or {}).get("eventType") == "thread.started"), None)
                turns.append(row)
                return row

            result["limitsBefore"] = call("connected_limits_command", {"refresh": True, "wait": True})
            weekly = codex_weekly(result["limitsBefore"])
            if weekly is None or weekly >= args.codex_stop:
                raise SystemExit(f"No model turn: Codex weekly is {weekly}% (needs a fresh reading below {args.codex_stop}%).")
            turn("Reply with exactly: first. No tools." + RULE)
            page.wait_for_timeout(args.idle_before_type * 1000)
            turn("Reply with exactly: second, after reading and typing slowly. No tools." + RULE, slow=args.type_seconds)
            result["idle"] = {**result.get("idle", {}), "prepare": args.prepare, "idleBeforeTypeSeconds": args.idle_before_type, "turns": turns}
            warm = ROOT / ".agent_control/neyvia_agent/warm-sessions.json"
            result["idle"]["warmProcesses"] = json.loads(warm.read_text(encoding="utf-8")) if warm.is_file() else None
            result["limitsAfter"] = call("connected_limits_command", {})
        result["build"] = context.request.get(base + "/desktop-entry.json").json()
        context.close()
    target = out / f"{label}.json"
    target.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    brief = {k: result.get(k) for k in ("label", "sessionId")}
    brief["open"] = {k: (result.get("open") or {}).get(k) for k in ("cachedPaintMs", "interactiveOpenMs", "freshMs")}
    brief["switchMs"] = [r["switchMs"] for r in result.get("switch", [])]
    brief.update({k: result[k] for k in ("sidebarRowWaitMs", "switchError", "dictate", "goalModeAfter") if k in result})
    if result.get("clear"):
        c = result["clear"]
        brief["clear"] = {"prepare": c["prepare"], "whileTyping": len(c["whileTyping"]), "stopSent": len(c["stopSent"]),
                          "otherAfterClear": len(c["otherAfterClear"]), "boxEmpty": c["boxEmpty"],
                          "answers": [r.get("answer") for r in c["whileTyping"] + c["afterClear"]]}
    if result.get("send"):
        brief["send"] = {k: result["send"].get(k) for k in ("optimisticMs", "firstWordsMs", "frameTiming", "frameTimingStreaming", "frameTimingTyping", "inputToFrame", "eventTiming", "typing", "afterSend")}
    if result.get("idle"):
        brief["idle"] = {k: result["idle"].get(k) for k in ("prepare", "typedForSeconds", "turns")}
    print(json.dumps({"receipt": str(target), **brief}, indent=1, default=str))


if __name__ == "__main__":
    main()
