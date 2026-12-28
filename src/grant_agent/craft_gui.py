"""A Craft app's own window, opened on Neyvia's private agent desktop: LAYA reads it, the agent clicks what LAYA
read, and the window is read again. Nothing appears on the person's screen; the zero-disturbance guard proves it."""
from __future__ import annotations

import base64
import os
import shutil
import time
import uuid
from pathlib import Path
from .cua_fast import physical_pixels


# ---------------------------------------------------------------- ArtCraft, the suite's generation IDE (window only)

def _file_version(path):
    """The product version from the executable's version resource (read, never run)."""
    import ctypes
    from ctypes import wintypes
    version = ctypes.WinDLL("version")
    size = version.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, data):
        return None
    pointer, length = ctypes.c_void_p(), wintypes.UINT()
    if not version.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length)) or length.value < 52:
        return None
    words = (ctypes.c_uint32 * 13).from_address(pointer.value)
    return f"{words[4] >> 16}.{words[4] & 0xFFFF}.{words[5] >> 16}"


def artcraft_exe(root=None):
    """The person's own ArtCraft: NEYVIA_ARTCRAFT_EXE, a linked copy, then the default install folders. Never a download."""
    from .craft_apps import _read_links
    from .program_links import allowed
    env = os.environ.get("NEYVIA_ARTCRAFT_EXE")
    if env and Path(env).is_file():
        return Path(env), "env:NEYVIA_ARTCRAFT_EXE"
    link = _read_links(root).get("artcraft") or {}
    if Path(link.get("exe", "")).is_file() and allowed(root, link, link["exe"]):
        return Path(link["exe"]), "linked"
    home = os.environ.get("NEYVIA_CRAFT_HOME")  # the same Craft folder locate() reads: ArtCraft/ or an unpacked artcraft-app/<version>/
    if home and (found := next((p for p in (Path(home) / "ArtCraft" / "artcraft.exe", *sorted(Path(home).glob("artcraft-app/*/artcraft.exe"), reverse=True)) if p.is_file()), None)):
        return found, "env:NEYVIA_CRAFT_HOME"
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("LOCALAPPDATA") and str(Path(os.environ["LOCALAPPDATA"]) / "Programs"), os.environ.get("ProgramFiles")):
        if base and (Path(base) / "ArtCraft" / "artcraft.exe").is_file():
            return Path(base) / "ArtCraft" / "artcraft.exe", "installed"
    return None, None


def artcraft_link(path, root=None):
    """Link an installed or unpacked artcraft.exe (or the folder holding it). An installer is refused: Neyvia never runs one."""
    from .craft_apps import CraftError, _write_link
    from .program_links import ask
    source = Path(str(path)).expanduser()
    if not source.exists():
        raise CraftError(f"{source} does not exist")
    exe = source if source.is_file() else next((c for c in (source / "artcraft.exe", *sorted(source.glob("*/artcraft.exe"))) if c.is_file()), None)
    if exe is None or exe.name.casefold() != "artcraft.exe":
        raise CraftError(f"No artcraft.exe at {source}; link the installed app or the folder it was unpacked into (Neyvia never runs an installer)")
    approved, refused = ask(root, [exe])
    if refused:
        return {**refused, "app": "artcraft"}
    row = {"exe": str(exe.resolve()), "version": _file_version(exe), "from": str(source), "linkedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _write_link(root, "artcraft", {**row, "approved": approved} if approved else row)
    return {"ok": True, "app": "artcraft", **row, "outputs": []}


def artcraft_status(root=None):
    from .craft_apps import _waiting
    exe, source = artcraft_exe(root)
    if exe is None:
        return {"app": "artcraft", "linked": False, "ok": False,
                "error": _waiting("artcraft", root) or "not linked; neyvia.mod.craft.artcraft_link takes your installed or unpacked artcraft.exe (Neyvia never downloads or runs an installer)"}
    return {"app": "artcraft", "linked": True, "ok": True, "exe": str(exe), "source": source, "version": _file_version(exe),
            "generation": "ArtCraft generates in the cloud with the person's own account and credits; Neyvia never signs in, signs up or spends credits"}


def _texts(png):
    """LAYA's reading of a capture: text -> bounds (window pixels)."""
    from .laya_glance_image import transcribe_image
    return {n["attributes"]["text"]: n["attributes"]["bounds"] for n in transcribe_image(png)["nodes"]
            if (n.get("attributes") or {}).get("text")}


def _capture(worker, window_id, target):
    last_error = None
    for _ in range(8):  # the capture lane's first call also loads its imaging library
        try:
            shot = worker.request("capture", {"windowId": window_id, "physicalPixels": True})
            target.write_bytes(base64.b64decode(shot["pngBase64"]))
            return shot["method"]
        except (TimeoutError, RuntimeError) as exc:
            last_error = exc
            time.sleep(1.0)
    raise RuntimeError(f"The Craft window could not be captured on the agent desktop: {last_error}") from last_error


class _Take:
    """A video of one window on the agent desktop: a thread reads the window at a steady rate through the same
    validated capture lane as the stills and pipes the frames to ffmpeg; a slow read repeats the last frame so the
    take keeps real time. Nothing is read from the person's screen."""

    def __init__(self, worker, window_id, path, fps=10):
        import subprocess
        import threading
        self.worker, self.window_id, self.path, self.fps = worker, window_id, Path(path), fps
        self.frames = self.reads = 0
        self.stop = threading.Event()
        self.encoder = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(fps), "-i", "-",
                                         "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                                         "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(self.path)],
                                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.thread = threading.Thread(target=self.run, name="craft-window-take", daemon=True)
        self.thread.start()

    def run(self):
        last, started = None, time.monotonic()
        while not self.stop.is_set():
            try:
                last = base64.b64decode(self.worker.request("capture", {"windowId": self.window_id, "physicalPixels": True})["pngBase64"])
                self.reads += 1
            except (TimeoutError, RuntimeError, KeyError):
                pass
            due = int((time.monotonic() - started) * self.fps) + 1
            while last is not None and self.frames < due:
                self.encoder.stdin.write(last)
                self.frames += 1
            time.sleep(max(0.0, started + self.frames / self.fps - time.monotonic()))

    def close(self):
        self.stop.set()
        self.thread.join(timeout=10)
        self.encoder.stdin.close()
        self.encoder.wait(timeout=120)
        return {"video": str(self.path), "fps": self.fps, "frames": self.frames, "distinctReads": self.reads}


@physical_pixels()
def window(app, file, *, root, out=None, click=None, expect=None, settle=4.0, record=0.0):
    """Open <app>.exe (beside the linked CLI) with a copy of ``file`` on a fresh agent desktop, capture and read it
    with LAYA, optionally click the text ``click`` (as LAYA read it) and read again; ``expect`` must then be read.
    ``record`` seconds (> 0) also films the window: from before the click until that many seconds after it."""
    from .craft_apps import CraftError, observe, window_program
    from .cua_guard import ZeroDisturbanceGuard
    from .cua_native import NativeWorker
    from .laya_glance import glance
    if app == "artcraft":
        if click:
            raise CraftError("ArtCraft's window is read-only for Neyvia: it never signs in, signs up or spends credits")
        gui, source = artcraft_exe(root)[0], None
        if gui is None:
            raise CraftError(artcraft_status(root)["error"])
    else:
        source = Path(file)
        if not source.is_file():
            raise CraftError(f"No file to open: {source}")
        gui = window_program(app, root)
        if not gui.is_file():
            raise CraftError(f"{gui.name} is not beside the linked {app}-cli.exe")
    out = Path(out or Path(root) / "craft-gui" / f"{app}-{time.strftime('%H%M%S')}")
    out.mkdir(parents=True, exist_ok=True)
    area = Path(root) / ".agent_control" / "craft-gui" / uuid.uuid4().hex
    area.mkdir(parents=True)
    argv = [str(gui)]
    if source is not None:
        document = area / source.name
        shutil.copy2(source, document)
        argv.append(str(document))
    # Profiles and caches stay in the task area (ArtCraft panics with a redirected TEMP or USERPROFILE).
    env = {key: str(area / key.lower()) for key in (("APPDATA", "LOCALAPPDATA") if app == "artcraft" else ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"))}
    for folder in env.values():
        Path(folder).mkdir()
    guard = ZeroDisturbanceGuard().start()
    worker = NativeWorker(profile_root=area, guard=guard)
    result = {"app": app, "file": str(source) if source else None, "ok": False}
    try:
        desktop = worker.isolation()
        desktop.admit_craft_gui(argv, root)
        started = time.monotonic()
        process = worker.launch(argv, cwd=str(area), env=env)
        rows = []
        while not rows and time.monotonic() - started < 30:
            rows = [w for w in worker.request("windows") if w.get("title") and w["bounds"]["width"] >= 320 and w["bounds"]["height"] >= 240]
            rows or time.sleep(0.5)
        if not rows:
            raise CraftError(f"{gui.name} showed no window on the agent desktop (exit {process.poll()})")
        target = max(rows, key=lambda w: w["bounds"]["width"] * w["bounds"]["height"])
        result.update(window={"title": target["title"], "bounds": target["bounds"], "desktop": desktop.name, "isolation": target.get("isolation")},
                      openedS=round(time.monotonic() - started, 1))
        time.sleep(max(settle, 12.0) if app == "artcraft" else settle)  # the document (ArtCraft: its web view) paints after the window appears
        take = None
        png = out / f"{app}-window.png"
        result["captureMethod"] = _capture(worker, target["windowId"], png)
        seen = _texts(png)
        judged = glance(screenshot=str(png), root=str(root), record=False)
        result.update(capture=str(png), read=sorted(seen), glance={"admitted": judged["admitted"], "broken": judged["broken"], "bugs": judged["bugs"][:5]})
        # Warm and validate the capture lane before the recorder competes for it.
        # Recording still begins before any click, preserving the before/after journey.
        take = _Take(worker, target["windowId"], out / f"{app}-take.mp4") if record else None
        if click:
            if click not in seen:
                raise CraftError(f"LAYA did not read {click!r} in the {app} window (read: {sorted(seen)[:30]})")
            tree = worker.request("inspect", {"windowId": target["windowId"]}).get("tree") or []
            box, frame = seen[click], target["bounds"]
            point = (int(frame["x"] + box["x"] + box["w"] / 2), int(frame["y"] + box["y"] + box["h"] / 2))
            acted = worker.request("action", {"windowId": target["windowId"], "elementId": tree[0]["id"], "action": "pointClick", "x": point[0], "y": point[1]})
            time.sleep(1.5)
            after = out / f"{app}-after.png"
            _capture(worker, target["windowId"], after)
            seen = _texts(after)
            result.update(clicked={"text": click, "at": point, "mechanism": acted.get("mechanism"), "delivery": acted.get("delivery"),
                                   "foregroundPreserved": acted.get("foregroundPreserved")}, after=str(after), readAfter=sorted(seen))
        if take:
            time.sleep(float(record))
            result["take"] = take.close()
            take = None
        if expect:
            result["expectSeen"] = expect in seen
        result["ok"] = bool(result.get("expectSeen", True))
    finally:
        if locals().get("take"):
            take.close()
        worker.close()
        receipt = guard.close()
        result["guard"] = {"ok": receipt.get("ok"), "violations": receipt.get("violations"), "foregroundChanges": receipt.get("foreground_changes"),
                           "newVisibleWindows": receipt.get("new_visible_windows"), "injectedMouse": receipt.get("injected_mouse_events"),
                           "injectedKeyboard": receipt.get("injected_keyboard_events")}
        shutil.rmtree(area, ignore_errors=True)
    result["ok"] = result["ok"] and bool(result["guard"]["ok"]) and not result["guard"]["violations"]
    result["outputs"] = [{**observe(p), "kind": "image"} for p in (result.get("capture"), result.get("after")) if p]
    if result.get("take"):
        result["outputs"].append({**observe(result["take"]["video"]), "kind": "video"})
    result["path"] = result.get("after") or result.get("capture")
    return result
