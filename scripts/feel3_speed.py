"""Speed of the chat the way a person meets it (plan 40 ideas 7, 9, 34), on a scratch service with a copy of live chats.

    python scripts/feel3_speed.py open  --chat <id> --runs 10 [--phone]       reload into the last chat
    python scripts/feel3_speed.py send  --chat <id> --runs 10 [--route codex|claude]   warm first words + streaming frames
    python scripts/feel3_speed.py prep  --chat <id> --runs 10 --prepare on|off --idle 40   typing prep (34)

Every number comes from the page's own clock (performance.now from navigation, event.timeStamp, requestAnimationFrame);
the driver's clock only bounds waits. One JSON per run (raw lists) plus a summary with median and worst, under --out.
Headless Chrome, every request outside the scratch base refused: no window, no live port, no outside site. Each model
turn is a one-sentence answer and carries the PC's process rule. Never port 47881.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
RULE = " Never stop processes by name: no image-name taskkill, no Stop-Process by name, no pkill or killall."
TYPED = "next step please, every letter should land: 0123456789 ok"
SEND_PROMPTS = ["In one sentence, what is a river delta?", "In one sentence, why is the sky blue?", "In one sentence, what does a compiler do?",
                "In one sentence, what is photosynthesis?", "In one sentence, what is a prime number?", "In one sentence, what causes tides?",
                "In one sentence, what is a hash table?", "In one sentence, what is inflation?", "In one sentence, what does DNS do?",
                "In one sentence, what is a glacier?", "In one sentence, what is latency?", "In one sentence, what is a sonnet?"]
# Real requests naming this worktree's tracked files: the agent's first useful step is reading one of them.
PREP_REQUESTS = ["Read src/grant_agent/typing_prepare.py and tell me in one sentence what MAX_FILES limits.",
                 "Read web/src/neyvia/next/nxPlanModel.js and tell me in one sentence when the checklist bar shows.",
                 "Read src/grant_agent/warm_sessions.py and tell me in one sentence what limits() returns.",
                 "Read scripts/feel3_speed.py and tell me in one sentence what the open step measures.",
                 "Read src/grant_agent/motion_review.py and tell me in one sentence what motion.compare makes.",
                 "Read web/src/neyvia/next/NxWithoutAsking.jsx and tell me in one sentence what the Remove button does.",
                 "Read src/grant_agent/feel3_checks.py and tell me in one sentence what calm_voice checks.",
                 "Read web/src/neyvia/next/nxChatPanel.css and tell me in one sentence what content-visibility is used for.",
                 "Read src/grant_agent/project_preview.py and tell me in one sentence what feel_note returns.",
                 "Read scripts/feel3_fix_contracts.py and tell me in one sentence what it compares."]

INSTRUMENT = r"""() => {
 const f = window.feel = { frames: [], frameAt: [], longTasks: [], events: [], inputs: [], writes: [], keys: [], armed: false,
   interactiveOpenMs: null, cachedPaintMs: null, freshMs: null, blocks: new Map(), sentAt: null };
 let last = 0;
 const frame = now => { if (last) { f.frames.push(+(now - last).toFixed(2)); f.frameAt.push(+now.toFixed(1)); } last = now; requestAnimationFrame(frame); };
 requestAnimationFrame(frame);
 try { new PerformanceObserver(l => { for (const e of l.getEntries()) f.longTasks.push({ at: +e.startTime.toFixed(1), ms: +e.duration.toFixed(1) }); }).observe({ type: 'longtask', buffered: true }); } catch {}
 try { new PerformanceObserver(l => { for (const e of l.getEntries()) f.events.push({ name: e.name, at: +e.startTime.toFixed(1), ms: e.duration }); }).observe({ type: 'event', durationThreshold: 16, buffered: true }); } catch {}
 // Long chats draw only what is on screen: each thread block's content-visibility state as the browser reports it.
 addEventListener('contentvisibilityautostatechange', e => { const key = e.target?.dataset?.threadBlock; if (key) f.blocks.set(key, e.skipped); }, true);
 document.addEventListener('input', e => { if (e.target?.tagName === 'TEXTAREA') { const at = e.timeStamp; requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = () => f.inputs.push(+(performance.now() - at).toFixed(1)); c.port2.postMessage(0); }); } }, true);
 // The dropped letter: while armed, every script write to a textarea's value is kept with its stack, and every key.
 const valueOf = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
 Object.defineProperty(HTMLTextAreaElement.prototype, 'value', { configurable: true, get() { return valueOf.get.call(this); },
   set(v) { if (f.armed && f.writes.length < 200) f.writes.push({ t: +performance.now().toFixed(1), before: valueOf.get.call(this).slice(-40), value: String(v).slice(-40), disabled: this.disabled, stack: (new Error().stack || '').split('\n').slice(2, 8).join(' | ').slice(0, 600) }); return valueOf.set.call(this, v); } });
 for (const type of ['keydown', 'input']) document.addEventListener(type, e => { if (f.armed && f.keys.length < 400) f.keys.push({ t: +performance.now().toFixed(1), type, key: e.key ?? e.data ?? null, value: e.target?.value?.slice?.(-40) ?? null, disabled: !!e.target?.disabled }); }, true);
 // Disabled flips of the box while armed (the old dropped-letter cause).
 new MutationObserver(list => { for (const m of list) if (f.armed && m.target.tagName === 'TEXTAREA') f.keys.push({ t: +performance.now().toFixed(1), type: 'disabled', key: m.target.disabled }); })
   .observe(document, { subtree: true, attributes: true, attributeFilter: ['disabled'] });
 const observe = () => {
   const splash = document.getElementById('neyvia-startup');
   const visible = (!splash || splash.dataset.state === 'leaving') && !document.querySelector('.nx-root.has-onboarding');
   if (splash?.dataset.cached === 'true' && f.cachedPaintMs === null && document.querySelector('#neyvia-cached-chat')?.innerText.trim()) f.cachedPaintMs = performance.now();
   const messages = document.querySelectorAll('.nx-msg-assistant, .nx-msg-user');
   if (visible && f.interactiveOpenMs === null && [...messages].some(e => e.innerText.trim())) f.interactiveOpenMs = performance.now();
   const heading = document.querySelector('.nx-head-title h1')?.innerText.trim();
   if (visible && f.freshMs === null && heading && heading !== 'Loading…') f.freshMs = performance.now();
   if (f.sentAt !== null) {
     const ids = new Set(f.before);
     if (f.optimisticMs === null && [...document.querySelectorAll('.nx-msg-user')].some(e => !ids.has(e.dataset.itemId))) f.optimisticMs = performance.now() - f.sentAt;
     const words = [...document.querySelectorAll('.nx-msg-assistant')].find(e => !ids.has(e.dataset.itemId) && e.innerText.trim());
     if (words && f.firstWordsMs === null) { f.firstWordsMs = performance.now() - f.sentAt; f.answerId = words.dataset.itemId; }
     const tool = [...document.querySelectorAll('.nx-tool, .nx-thread-diff')].find(e => !ids.has(e.dataset.itemId));
     if (tool && f.firstToolMs === null) { f.firstToolMs = performance.now() - f.sentAt; f.firstTool = tool.innerText.trim().slice(0, 120); }
     const answer = f.answerId && document.querySelector(`.nx-msg-assistant[data-item-id="${CSS.escape(f.answerId)}"]`);
     const length = answer ? answer.innerText.length : 0;
     if (length !== f.answerLength) { f.answerLength = length; f.answerChangedAt = performance.now(); }
   }
 };
 new MutationObserver(observe).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['data-state', 'class'] });
 document.addEventListener('submit', () => {
   f.before = [...document.querySelectorAll('[data-item-id]')].map(e => e.dataset.itemId);
   f.frames = []; f.frameAt = []; f.longTasks = []; f.events = []; f.optimisticMs = null; f.firstWordsMs = null; f.firstToolMs = null;
   f.answerId = null; f.answerLength = 0; f.answerChangedAt = null; f.sentAt = performance.now();
 }, true);
}"""


def stat(values):
    values = sorted(v for v in values if isinstance(v, (int, float)))
    if not values:
        return {"count": 0}
    return {"count": len(values), "median": values[len(values) // 2], "worst": values[-1], "best": values[0]}


def load():
    try:
        import psutil
        return {"cpuPercent": psutil.cpu_percent(interval=0.5), "memoryPercent": psutil.virtual_memory().percent}
    except Exception:  # noqa: BLE001
        return {}


class Page:
    def __init__(self, playwright, base, phone=False, video=None):
        self.base = base
        self.browser = playwright.chromium.launch(headless=True, channel="chrome", args=["--mute-audio", "--no-first-run"])
        options = {"viewport": {"width": 390, "height": 844} if phone else {"width": 1440, "height": 900},
                   "device_scale_factor": 3 if phone else 1, "is_mobile": phone, "has_touch": phone}
        if video:
            options.update(record_video_dir=str(video), record_video_size=options["viewport"])
        self.context = self.browser.new_context(**options)
        self.context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) or route.request.url.startswith("data:")
                           or route.request.url.startswith("blob:") else route.abort())
        if not self.context.request.post(base + "/api/auth/local-session", data={}).ok:
            raise RuntimeError("scratch sign-in failed")
        self.context.add_init_script(INSTRUMENT)
        self.page = self.context.new_page()

    def api(self, command, payload, timeout=120000):
        response = self.context.request.post(self.base + "/api/backend", data={"command": command, "payload": payload}, timeout=timeout)
        data = response.json()
        if not response.ok or data.get("ok") is False:
            raise RuntimeError(f"{command}: HTTP {response.status}: {data.get('error')}")
        return data.get("data", data)

    def feel(self, expr):
        return self.page.evaluate(f"() => {{ const f = window.feel; return {expr}; }}")

    def close(self):
        video = self.page.video
        self.context.close()
        self.browser.close()
        return video.path() if video else None


def open_runs(args, out: Path) -> dict:
    rows = []
    with sync_playwright() as playwright:
        for number in range(args.runs):
            run = Page(playwright, args.base, phone=args.phone)
            try:
                # The person's last chat: Neyvia reopens the chat it showed last (the reload path).
                run.page.add_init_script("localStorage.setItem('nx.lastChat', %s)" % json.dumps(json.dumps(args.chat)))
                run.page.goto(f"{args.base}/control?chat={args.chat}", wait_until="domcontentloaded", timeout=120000)
                run.page.wait_for_function("() => window.feel && window.feel.interactiveOpenMs !== null", timeout=120000)
                run.page.wait_for_timeout(2500)
                facts = run.feel("({ interactiveOpenMs: f.interactiveOpenMs, cachedPaintMs: f.cachedPaintMs, freshMs: f.freshMs, "
                                 "blocks: document.querySelectorAll('.nx-thread-block').length, skipped: [...f.blocks.values()].filter(Boolean).length, "
                                 "reported: f.blocks.size, contentVisibility: getComputedStyle(document.querySelector('.nx-thread-block') || document.body).contentVisibility, "
                                 "nodes: document.getElementsByTagName('*').length, longTasks: f.longTasks, worstFrame: Math.max(0, ...f.frames) })")
                # Scroll to the top of the thread: blocks far away are skipped again, the ones in view are drawn.
                run.page.evaluate("() => { const s = document.querySelector('.nx-thread-scroll, .nx-thread, main'); if (s) s.scrollTop = 0; }")
                run.page.wait_for_timeout(1200)
                facts["afterScrollTop"] = run.feel("({ skipped: [...f.blocks.values()].filter(Boolean).length, reported: f.blocks.size })")
                facts.update(run=number + 1, phone=args.phone, machine=load())
                if number == 0:
                    facts["shot"] = str(out / f"{args.label}-open.png")
                    run.page.screenshot(path=facts["shot"])
                rows.append(facts)
                (out / f"{args.label}-open-{number + 1:02d}.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
            finally:
                run.close()
    return {"interactiveOpenMs": stat([r["interactiveOpenMs"] for r in rows]), "cachedPaintMs": stat([r["cachedPaintMs"] for r in rows]),
            "freshMs": stat([r["freshMs"] for r in rows]), "blocks": rows[-1]["blocks"] if rows else None,
            "skippedAfterOpen": stat([r["skipped"] for r in rows]), "rows": len(rows)}


def wait_turn_end(run: Page, sid: str, timeout=240):
    began = time.monotonic()
    while time.monotonic() - began < timeout:
        page = run.api("connected_session_read_command", {"id": sid, "limit": 4}) or {}
        state = (page.get("run") or {}).get("state")
        if state in {"completed", "failed", "cancelled", "interrupted", "stopped", "error", "idle", None} and \
                run.feel("f.firstWordsMs !== null && f.answerChangedAt !== null && performance.now() - f.answerChangedAt > 1500"):
            return state
        time.sleep(1)
    return "timeout"


def choose_route(run: Page, sid: str, route: str, prepare: bool | None = None):
    model = {"codex": "neyvia-agent|openai-codex|gpt-6-luna", "claude": "claude-code|claude-code|haiku"}[route]
    run.page.add_init_script("""([id, model, prepare]) => { localStorage.setItem('nx.amplify.mode', JSON.stringify('off'));
        localStorage.setItem('nx.choice.' + id, JSON.stringify({ model, effort: 'low', permission: 'read-only' }));
        if (prepare === false) localStorage.setItem('nx.composer.prepare', 'false'); else if (prepare === true) localStorage.removeItem('nx.composer.prepare'); }""",
                             [sid, model, prepare])


def box(run: Page):
    return run.page.locator(".nx-composer textarea, textarea[placeholder^='Message']").first


def send_runs(args, out: Path) -> dict:
    rows = []
    with sync_playwright() as playwright:
        run = Page(playwright, args.base, phone=args.phone, video=out / f"{args.label}-video" if args.video else None)
        try:
            choose_route(run, args.chat, args.route)
            run.page.goto(f"{args.base}/control?chat={args.chat}", wait_until="domcontentloaded", timeout=120000)
            run.page.wait_for_function("() => window.feel && window.feel.interactiveOpenMs !== null", timeout=120000)
            for number in range(args.runs + 1):   # run 0 warms the chat and is not counted
                text = SEND_PROMPTS[number % len(SEND_PROMPTS)] + RULE
                box(run).click()
                box(run).fill(text)
                run.page.keyboard.press("Enter")
                # Type the next message at once while the reply arrives: every letter must land.
                run.page.evaluate("() => { window.feel.armed = true; window.feel.writes = []; window.feel.keys = []; }")
                box(run).press_sequentially(TYPED, delay=35)
                state = wait_turn_end(run, args.chat)
                facts = run.feel("({ optimisticMs: f.optimisticMs, firstWordsMs: f.firstWordsMs, firstToolMs: f.firstToolMs, answerLength: f.answerLength, "
                                 "streamFrames: f.frames.filter((ms, i) => f.firstWordsMs !== null && f.frameAt[i] >= f.sentAt + f.firstWordsMs && f.frameAt[i] <= (f.answerChangedAt || 0)), "
                                 "longTasks: f.longTasks, inputs: f.inputs.splice(0), writes: f.writes, keys: f.keys })")
                typed = box(run).input_value()
                run.page.evaluate("() => { window.feel.armed = false; }")
                box(run).fill("")
                frames = facts.pop("streamFrames")
                facts.update(run=number, state=state, typedExactly=typed == TYPED, boxValue=typed, streamFrameCount=len(frames),
                             streamWorstFrameMs=max(frames) if frames else None, streamFramesOver50=sum(ms > 50 for ms in frames),
                             streamFrames=frames, machine=load(), counted=number > 0)
                if number == 1:
                    facts["shot"] = str(out / f"{args.label}-send.png")
                    run.page.screenshot(path=facts["shot"])
                rows.append(facts)
                (out / f"{args.label}-send-{number:02d}.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
                run.page.wait_for_timeout(1500)
        finally:
            run.close()
    counted = [r for r in rows if r["counted"]]
    return {"firstWordsMs": stat([r["firstWordsMs"] for r in counted]), "optimisticMs": stat([r["optimisticMs"] for r in counted]),
            "streamWorstFrameMs": stat([r["streamWorstFrameMs"] for r in counted]), "streamFramesOver50": sum(r["streamFramesOver50"] for r in counted),
            "streamFrames": sum(r["streamFrameCount"] for r in counted), "typedExactly": sum(r["typedExactly"] for r in counted),
            "typingInputToPaintMs": stat([ms for r in counted for ms in r["inputs"]]), "rows": len(counted)}


def tree_digest(folder: Path) -> str:
    """Tracked files' content and the work tree status: unchanged means nothing was written."""
    status = subprocess.run(["git", "-C", str(folder), "status", "--porcelain", "-z"], capture_output=True, timeout=60).stdout
    listed = subprocess.run(["git", "-C", str(folder), "ls-files", "-s", "-z"], capture_output=True, timeout=60).stdout
    return hashlib.sha256(status + listed).hexdigest()


def prep_runs(args, out: Path) -> dict:
    rows = []
    prepare = args.prepare == "on"
    with sync_playwright() as playwright:
        run = Page(playwright, args.base)
        try:
            choose_route(run, args.chat, args.route, prepare)
            seen = []
            run.page.on("request", lambda request: seen.append({"url": request.url, "at": time.time()}) if "prepare" in request.url or "typing" in request.url else None)
            run.page.goto(f"{args.base}/control?chat={args.chat}", wait_until="domcontentloaded", timeout=120000)
            run.page.wait_for_function("() => window.feel && window.feel.interactiveOpenMs !== null", timeout=120000)
            for number in range(args.runs):
                text = PREP_REQUESTS[number % len(PREP_REQUESTS)] + RULE
                run.page.wait_for_timeout(args.idle * 1000)   # reading: the warm session idles out (scratch idle window)
                before = tree_digest(ROOT)
                run.page.evaluate("() => { window.feel.inputs = []; }")
                box(run).click()
                half = len(text) // 2
                box(run).press_sequentially(text[:half], delay=45)
                run.page.wait_for_timeout(1200)   # a pause while thinking: the moment typing prep acts
                box(run).press_sequentially(text[half:], delay=45)
                run.page.wait_for_timeout(1500)
                written = tree_digest(ROOT) != before
                typing = run.feel("f.inputs.splice(0)")
                calls = len(seen)
                run.page.keyboard.press("Enter")
                state = wait_turn_end(run, args.chat, timeout=300)
                facts = run.feel("({ firstToolMs: f.firstToolMs, firstTool: f.firstTool, firstWordsMs: f.firstWordsMs })")
                useful = [v for v in (facts["firstToolMs"], facts["firstWordsMs"]) if v is not None]
                facts.update(run=number + 1, prepare=prepare, state=state, firstUsefulMs=min(useful) if useful else None,
                             wroteWhileTyping=written, prepareRequests=calls, typingInputToPaintMs=typing, machine=load())
                seen.clear()
                rows.append(facts)
                (out / f"{args.label}-prep-{number + 1:02d}.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
        finally:
            run.close()
    return {"prepare": prepare, "firstUsefulMs": stat([r["firstUsefulMs"] for r in rows]), "firstToolMs": stat([r["firstToolMs"] for r in rows]),
            "typingInputToPaintMs": stat([ms for r in rows for ms in r["typingInputToPaintMs"]]),
            "wroteWhileTyping": sum(r["wroteWhileTyping"] for r in rows), "prepareRequests": sum(r["prepareRequests"] for r in rows), "rows": len(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["open", "send", "prep"])
    parser.add_argument("--base", default="http://127.0.0.1:48419")
    parser.add_argument("--chat", required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", default=str(ROOT / ".neyvia" / "runs" / "feel3-speed"))
    parser.add_argument("--phone", action="store_true")
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--route", choices=["codex", "claude"], default="codex")
    parser.add_argument("--prepare", choices=["on", "off"], default="on")
    parser.add_argument("--idle", type=int, default=40)
    args = parser.parse_args()
    if args.base.rstrip("/").endswith(":47881"):
        raise SystemExit("Never the live service.")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    summary = {"open": open_runs, "send": send_runs, "prep": prep_runs}[args.step](args, out)
    summary.update(step=args.step, label=args.label, chat=args.chat, startedAt=started, endedAt=time.strftime("%Y-%m-%dT%H:%M:%S"),
                   route=args.route, phone=args.phone)
    (out / f"{args.label}-{args.step}-summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
