"""Private headless watch for the bundled Stance fight, using the normal game HUD and inputs."""
from __future__ import annotations

from collections import deque
from pathlib import Path
import re
import secrets
import threading
import time

GAME_PATH = "proof/idea-atlas/games/stance-real.html"
GAME = Path(__file__).resolve().parents[2] / GAME_PATH


def game_file(root):
    """The bundled fight: releases leave proof/ out, so prefer the workspace copy, then the one beside the code."""
    for candidate in (Path(root) / GAME_PATH, GAME):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Stance is not in this workspace: {GAME_PATH} is missing")
OBSERVER = Path(__file__).with_name("stance_scene.js")
GAME_URL = "http://stance.invalid/stance-real.html?new"


def parse_rule(line):
    match = re.fullmatch(r"when (?:cue (wind|attack|opening)|(rhythm)) -> key (Space|[jwasd])(?: cooldown ([1-9]\d{0,3})ms)?", line)
    if not match:
        raise ValueError("Use when cue attack -> key Space or when rhythm -> key j cooldown 1500ms")
    cooldown = int(match[4] or 0)
    if match[2] and cooldown < 100:
        raise ValueError("A rhythm needs a cooldown of at least 100ms")
    return {"cue": match[1] or "rhythm", "key": match[3], "cooldown": cooldown}


class GameWatch:
    def __init__(self, owner, root, hz, seconds, record):
        self.owner = owner
        self.id = "watch-" + secrets.token_hex(8)
        self.hz, self.seconds = hz, seconds
        self.size = {"width": 960, "height": 540}
        self.cv = threading.Condition()
        self.edit_lock = threading.Lock()
        self.pending = None
        self.revision = self.seq = self.frames = 0
        self.rules = []
        self.rows = deque(maxlen=240)
        self.active, self.ready = True, False
        self.error, self.capture, self.result = "", "", ""
        self.folder = root / ".neyvia/perception/captures" / self.id if record else None
        self.game = game_file(root)

    def start(self):
        threading.Thread(target=self._run, daemon=True, name=self.id).start()
        return self.read()

    def _run(self):
        try:
            from .installed_browser import sync_playwright
            with sync_playwright() as pw:
                channel = None if Path(pw.chromium.executable_path).exists() else "chrome"
                browser = pw.chromium.launch(channel=channel, headless=True, chromium_sandbox=True,
                                             args=["--mute-audio", "--disable-background-networking"])
                try:
                    opts = {"record_video_dir": str(self.folder), "record_video_size": self.size} if self.folder else {}
                    ctx = browser.new_context(viewport=self.size, accept_downloads=False, service_workers="block", **opts)
                    try:
                        ctx.route("**/*", lambda route: route.fulfill(path=self.game, content_type="text/html")
                                  if route.request.url == GAME_URL else route.abort())
                        page = ctx.new_page()
                        page.goto(GAME_URL, timeout=30000)
                        page.evaluate("stance.wake()")
                        page.wait_for_function("stance.state === 'tavern'", timeout=10000)
                        page.evaluate(OBSERVER.read_text(encoding="utf-8"), {"hz": self.hz})
                        page.evaluate("stance.startJob('aldric')")
                        with self.cv:
                            self.ready = True
                            self.cv.notify_all()
                        self._pump(page)
                    finally:
                        ctx.close()
                    if self.folder:
                        self.capture = str(page.video.path())
                finally:
                    browser.close()
        except Exception as exc:
            self.error = str(exc)
        finally:
            with self.cv:
                self.active = False
                self.cv.notify_all()

    def _pump(self, page):
        end = time.monotonic() + self.seconds
        while time.monotonic() < end:
            with self.cv:
                if self.pending:
                    lines, compiled = self.pending
                    page.evaluate("([r,v]) => stanceWatch.install(r,v)", [compiled, self.revision + 1])
                    self.rules = lines
                    self.revision += 1
                    self.pending = None
                    self.cv.notify_all()
            sample = page.evaluate("stanceWatch.drain()")
            with self.cv:
                self.frames = sample["frames"]
                self.result = sample["result"]
                for row in sample["batches"]:
                    self.seq += 1
                    self.rows.append({**row, "cursor": self.seq, "kind": "frame", "lines": [
                        f"{line} t={row['tMs']}ms" for line in row["lines"]]})
            if sample["finished"]:
                return
            page.wait_for_timeout(40)
        self.error = "Watch duration elapsed"

    def replace(self, rules):
        compiled = [parse_rule(line) for line in rules]
        with self.edit_lock, self.cv:
            if not self.active:
                raise ValueError(self.error or "Fight finished")
            self.pending = (list(rules), compiled)
            if not self.cv.wait_for(lambda: self.pending is None or not self.active, timeout=45):
                self.pending = None
                raise TimeoutError("Game did not acknowledge the edit")
            if self.pending is not None:
                raise ValueError(self.error or "Fight ended before edit")
            return {"watch": self.id, "rules": list(self.rules), "revision": self.revision}

    def read(self, cursor=0, limit=12):
        with self.cv:
            if cursor > self.seq:
                raise ValueError("Cursor is ahead of this watch")
            rows = [r for r in self.rows if r["cursor"] > cursor][:limit]
            return {"watch": self.id, "active": self.active, "ready": self.ready, "error": self.error,
                    "frames": self.frames, "size": list(self.size.values()), "hz": self.hz, "seconds": self.seconds,
                    "rules": list(self.rules), "revision": self.revision, "capture": self.capture, "result": self.result,
                    "cursor": rows[-1]["cursor"] if rows else cursor, "latest": self.seq, "batches": rows,
                    "lost": max(0, self.rows[0]["cursor"] - cursor - 1) if self.rows else 0}
