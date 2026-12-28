"""Feel tuning (plan 40 idea 55), timed from the right moment, and kept by a later chat in the same project.

    python scripts/feel3_feel_timing.py timing [rounds]   # each feel click: input event -> first frame showing it, both previews
    python scripts/feel3_feel_timing.py later             # a NEW chat in the project keeps the chosen feel

The old measurement (plans/logs/nx41/preview/preview_proof.py phase_feelboth) started a Python clock before Playwright's
click() and polled the frames from Python every 10 ms: it timed Playwright's actionability wait and the polling round
trips, not the page. Here the start is the click's own pointerdown (event.timeStamp on the page clock, absolute through
performance.timeOrigin) and the end is the first requestAnimationFrame in each preview frame whose document shows the
chosen style, on that frame's own clock (also absolute through its timeOrigin). The old way is still recorded beside it
("driverMs") so the difference is visible.

Before: the scratch service on 48419 (python ../scratch.py start feel3 <dist>) and the plant-shop Vite dev server on
127.0.0.1:5419 (.neyvia/proj/plant-shop, started and stopped by PID by the operator). The 'later' chat is a Claude Code
Haiku chat started by the scratch service in that project; the project carries a hook refusing process kills by name.
Receipts: .neyvia/runs/feel3-feel/<phase>.json and PNGs. Never port 47881.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PREVIEW_RUN_DIR", str(ROOT / ".neyvia" / "runs" / "feel3-feel"))
spec = importlib.util.spec_from_file_location("preview_proof", ROOT / "plans/logs/nx41/preview/preview_proof.py")
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)
proof.BASE = "http://127.0.0.1:48419"
proof.DEV = "http://127.0.0.1:5419/"
OUT = proof.OUT

# In each preview frame: every animation frame, read the feel the document shows; keep each change with its time.
WATCH = """() => { if (window.__feel) return; const w = window.__feel = { seen: [] };
  const read = () => { const s = getComputedStyle(document.documentElement);
    return [document.documentElement.getAttribute('data-nx-feel'), s.zoom, s.filter, matchMedia('(prefers-reduced-motion: reduce)').matches].join('|'); };
  let last = null;
  const tick = ts => { const now = read(); if (now !== last) { w.seen.push({ at: performance.timeOrigin + ts, value: now }); last = now; } requestAnimationFrame(tick); };
  requestAnimationFrame(tick); }"""
# In Neyvia's page: when the person presses a feel control (pointerdown, the input's own timestamp).
PRESSES = """() => { if (window.__presses) return; window.__presses = [];
  addEventListener('pointerdown', e => { if (e.target.closest?.('.nx-pp-feel')) window.__presses.push(performance.timeOrigin + e.timeStamp); }, { capture: true }); }"""
WANT = {"comfortable 1 normal": "comfortable 1 normal|1|none|false", "compact 1 normal": "compact 1 normal|0.88|none|false",
        "compact 0 normal": "compact 0 normal|0.88|none|true", "compact 0 high": "compact 0 high|0.88|contrast(1.28) saturate(1.06)|true"}


def phase_timing(rounds: int = 3) -> dict:
    from playwright.sync_api import sync_playwright
    sid = proof.state()["sid"]
    steps = []
    with sync_playwright() as playwright:
        run = proof.Run(playwright)
        try:
            proof.open_chat(run, sid)
            proof.open_live(run)
            run.page.get_by_role("button", name="Show panel full screen (F)").click()
            run.page.wait_for_timeout(800)
            run.page.locator('.nx-pp-bar [role="radio"]', has_text="Both").click()
            frames = {"desktop": proof.frame(run, "Desktop"), "phone": proof.frame(run, "Phone")}
            for content in frames.values():
                content.evaluate(WATCH)
            run.page.evaluate(PRESSES)
            run.page.get_by_role("button", name="Feel: density, motion, contrast").click()
            panel = run.page.locator(".nx-pp-feel")
            reset = panel.get_by_role("button", name="Reset to the page's own")

            def act(label, expect, click):
                pressed_before = run.page.evaluate("() => window.__presses.length")
                began = time.monotonic()
                click()
                seen, settled = {}, None
                while time.monotonic() - began < 5:
                    seen = {name: content.evaluate("() => window.__feel.seen") for name, content in frames.items()}
                    if all(rows and rows[-1]["value"] == WANT[expect] for rows in seen.values()):
                        settled = time.monotonic()
                        break
                    run.page.wait_for_timeout(10)
                presses = run.page.evaluate("() => window.__presses")[pressed_before:]
                down = presses[0] if presses else None
                per_frame = {}
                for name, rows in seen.items():
                    hit = next((row for row in rows if down is not None and row["at"] >= down and row["value"] == WANT[expect]), None)
                    per_frame[name] = round(hit["at"] - down, 1) if hit else None
                both = [ms for ms in per_frame.values() if ms is not None]
                steps.append({"after": label, "expect": expect, "inputToFrameMs": per_frame,
                              "bothShowMs": max(both) if len(both) == len(per_frame) else None,
                              "driverMs": round((settled - began) * 1000) if settled else None, "presses": len(presses)})

            for number in range(rounds):
                if reset.is_enabled():
                    act(f"round {number + 1}: Reset", "comfortable 1 normal", lambda: reset.click())
                for name, expect in (("Compact", "compact 1 normal"), ("Off", "compact 0 normal"), ("High", "compact 0 high")):
                    act(f"round {number + 1}: {name}", expect, lambda name=name: panel.locator('[role="radio"]', has_text=name).click())
            stored = run.ui("feel.get", {"id": run.preview_id()})["feel"]
            shot = run.shot("feel-timing-end")
        finally:
            run.close()
    values = sorted(step["bothShowMs"] for step in steps if step["bothShowMs"] is not None)
    driver = sorted(step["driverMs"] for step in steps if step["driverMs"] is not None)
    receipt = {"steps": steps, "stored": stored, "shot": shot,
               "inputToBothFrames": {"n": len(values), "medianMs": values[len(values) // 2] if values else None, "worstMs": values[-1] if values else None},
               "oldDriverClock": {"n": len(driver), "medianMs": driver[len(driver) // 2] if driver else None, "worstMs": driver[-1] if driver else None}}
    proof.save("feel-timing", receipt)
    return receipt


LATER_REQUEST = "Make the Subscribe button (.cta in src/styles.css) pulse gently to draw attention."


def phase_later() -> dict:
    """A second chat in the same project, started after the choice: its agent is told the feel and keeps it."""
    from playwright.sync_api import sync_playwright
    proj = proof.PROJECT
    css_before = (proj / "src/styles.css").read_text(encoding="utf-8")
    with sync_playwright() as playwright:
        run = proof.Run(playwright)
        try:
            stored = run.ui("feel.get", {"id": run.preview_id()})["feel"] if proof.state().get("sid") else None
            made = run.api("connected_session_new_command", {"app": "claude-code", "cwd": str(proj), "requestId": f"feel3-later-{int(time.time())}",
                                                             "message": "Reply with the single word: ready. Use no tools.",
                                                             "options": {"model": "haiku", "permissionMode": "full"}}, timeout=240000)
            sid = made.get("sessionId")
            proof.remember(laterSid=sid)
            proof.wait_turn(run, sid, 0, timeout=300)
            proof.open_chat(run, sid)
            since = proof.last_seq(proof.chat_page(run, sid))
            typed = proof.type_and_send(run, LATER_REQUEST + proof.RULE)
            page, seconds = proof.wait_turn(run, sid, since, timeout=600)
            shot = run.shot("feel-later-answer")
            motion = {}
            for setting in ("reduce", "no-preference"):
                context = run.browser.new_context(reduced_motion=setting, viewport={"width": 1440, "height": 900})
                try:
                    probe = context.new_page()
                    probe.goto(proof.DEV, wait_until="networkidle", timeout=60000)
                    motion[setting] = probe.evaluate("() => { const s = getComputedStyle(document.querySelector('.cta')); "
                                                     "return {animationName: s.animationName, animationDuration: s.animationDuration}; }")
                finally:
                    context.close()
        finally:
            run.close()
    told = sorted(str(path) for path in (ROOT / ".agent_control/system-prompts/agent-addition").glob("*.txt")
                  if "Preview feel the user chose for this project" in path.read_text(encoding="utf-8", errors="replace"))
    receipt = {"sessionId": sid, "storedFeel": stored, "typed": typed, "turnSeconds": seconds, "answer": proof.last_answer(page)[:1500],
               "tools": proof.tools_used(page)[-12:], "agentToldFeel": told, "cssChanged": (proj / "src/styles.css").read_text(encoding="utf-8") != css_before,
               "motionByCss": motion, "shot": shot,
               "keptReducedMotion": motion["reduce"]["animationName"] in ("none", "") and motion["no-preference"]["animationName"] not in ("none", "")}
    proof.save("feel-later", receipt)
    return receipt


def phase_chat() -> str:
    """One Claude Code Haiku chat in the project (a one-word turn), the chat whose Live view the timing uses."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        run = proof.Run(playwright)
        try:
            made = run.api("connected_session_new_command", {"app": "claude-code", "cwd": str(proof.PROJECT), "requestId": f"feel3-chat-{int(time.time())}",
                                                             "message": "Reply with the single word: ready. Use no tools.",
                                                             "options": {"model": "haiku", "permissionMode": "full"}}, timeout=240000)
            sid = made.get("sessionId")
            proof.remember(sid=sid)
            proof.wait_turn(run, sid, 0, timeout=300)
            return sid
        finally:
            run.close()


if __name__ == "__main__":
    phase = sys.argv[1] if len(sys.argv) > 1 else "timing"
    if phase == "timing":
        phase_timing(int(sys.argv[2]) if len(sys.argv) > 2 else 3)
    elif phase == "later":
        phase_later()
    elif phase == "chat":
        phase_chat()
    else:
        raise SystemExit(f"unknown phase {phase}")
