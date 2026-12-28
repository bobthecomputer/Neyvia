"""Unity, end to end: one call changes a real Unity project, plays it and shows the result.

``gamedev.unity_change`` takes an intent and the concrete change (C# scripts, scene ops, GLB imports), then does
the whole chain itself in a hidden batch-mode editor: create the project when asked (forge starter or empty),
install the Neyvia bridge package (which carries the GLB importer), compile, apply, save, capture, play while
sampling tracked objects, and answer with the receipt, the frames and one contact sheet. ``gamedev.unity_editor``
keeps a hidden editor open with the live bridge so ``gamedev.action``/``wait`` drive it step by step.

Nothing is shown on Paul's desktop: the editor runs on a fresh private Win32 desktop inside a kill-on-close job, so
only processes this module started are ever stopped. Unity Hub from the Microsoft Store keeps the licence in its
MSIX private AppData; an editor started outside Hub reads %LOCALAPPDATA%\\Unity\\licenses, so the licence is synced
there before every launch (``licence``).
"""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

TEXT = {"type": "string"}
VEC = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 4}
OP = {"type": "object", "properties": {
    "op": {"enum": ["create", "add_component", "set", "delete", "import", "camera", "light"]},
    "name": TEXT, "parent": TEXT, "primitive": {"enum": ["Cube", "Sphere", "Capsule", "Cylinder", "Plane", "Quad"]},
    "target": TEXT, "type": TEXT, "component": TEXT, "source": TEXT, "dest": TEXT,
    "position": VEC, "rotation": VEC, "scale": VEC, "lookAt": VEC, "color": VEC,
    "fields": {"type": "object", "description": "serialized field -> value (number, bool, string, [x,y,z] or scene path)"}},
    "required": ["op"]}
# What Unity makes an object in a scene from, by itself or with a common package.
MODEL_FILES = frozenset(".glb .gltf .fbx .obj .dae .3ds .dxf .blend .max .ma .mb .c4d .skp .spm .st .st9 .usd .usda .usdc .usdz .prefab".split())
DEFINITIONS = [
    ("gamedev.unity_change",
     "Change a Unity project end to end in one call, hidden: give the intent and the change (scripts: C# files; ops: create "
     "objects, add_component with fields, set, delete, import a .glb, camera, light). Neyvia creates the project "
     "when asked (create: forge|empty), installs its bridge (with a GLB importer), compiles, applies, saves the scene, captures "
     "edit.png, plays for `play` seconds sampling `track` objects, and returns the receipt with stages, changes, compile errors, "
     "play errors, motion and frames plus sheet.png. A file it writes over is kept first and listed in replaced.",
     {"project": TEXT, "intent": TEXT, "create": {"enum": ["forge", "empty"]}, "scene": TEXT,
      "scripts": {"type": "array", "items": {"type": "object", "properties": {"path": TEXT, "source": TEXT}, "required": ["path", "source"]}},
      "ops": {"type": "array", "items": OP}, "play": {"type": "number", "minimum": 0, "maximum": 120},
      "track": {"type": "array", "items": TEXT}, "width": {"type": "integer", "minimum": 64, "maximum": 3840},
      "height": {"type": "integer", "minimum": 64, "maximum": 2160}},
     ["project", "intent"]),
    ("gamedev.unity_editor",
     "Open, check or close a hidden Unity editor for a project with the live Neyvia bridge, so gamedev.sessions/action/wait "
     "drive it step by step (apply, capture, write_script, reload, run, stop, inspect, transcribe, console). action: start|status|stop.",
     {"project": TEXT, "action": {"enum": ["start", "status", "stop"]}, "seconds": {"type": "integer", "minimum": 60, "maximum": 14400}},
     ["project", "action"]),
    ("gamedev.unity_status",
     "Read a Unity project's state without changing it: whether the editor and licence are ready, the hidden editor Neyvia "
     "runs for it and its bridge sessions, and the last gamedev.unity_change receipt (intent, ok, stages, frames, sheet, motion, "
     "error). The observer for Unity goals. Without a project: the licence, the editor version and every Unity project "
     "Neyvia knows, with each one's last run.",
     {"project": TEXT, "runs": {"type": "integer", "minimum": 0, "maximum": 50}},
     []),
    ("gamedev.unity_judge",
     "LAYA's verdict on a finished Unity run (the newest one, or run=<folder name>): compile and play errors, and every "
     "captured picture looked at (flat, black, missing-material magenta). brief: {objects: [names that must be in the scene], "
     "moves: [names that must move while playing], visibleChange: true}. goal is true only with no error and every brief fact met, "
     "and null when something it needs was not seen: unobserved says what and what to do.",
     {"project": TEXT, "run": TEXT, "brief": {"type": "object"}},
     ["project"]),
]
SOURCE = Path(__file__).resolve().parents[2]
BRIDGE = SOURCE / "scripts" / "gamedev" / "unity"
PACKAGE_NAMES = ("com.neyvia.bridge", "com.neyvia.gamedev-bridge")  # folder name; the old package name
MODULES = ["com.unity.modules.audio", "com.unity.modules.imageconversion", "com.unity.modules.imgui", "com.unity.modules.jsonserialize",
           "com.unity.modules.physics", "com.unity.modules.screencapture", "com.unity.modules.ui", "com.unity.modules.unitywebrequest"]
MAC_LICENCE = Path("/Library/Application Support/Unity/Unity_lic.ulf")  # a serial or file licence on a Mac, without a Hub sign-in
LICENCE_ERRORS = ("No valid Unity Editor license found", "Access token is unavailable", "'com.unity.editor.headless' was not found")
_editors: dict[str, dict] = {}
_editors_lock = threading.Lock()
_changes: dict[str, "Hidden"] = {}  # the batch editor of each running unity_change, so its owner can stop it


def open_editors() -> dict[str, dict]:
    """The hidden live editors this service holds: {casefolded project: {project, started}}."""
    with _editors_lock:
        return {key: {"project": entry["project"], "started": entry["started"]}
                for key, entry in _editors.items() if entry["process"].alive()}


def stop_run(project) -> bool:
    """End the batch editor of a running unity_change for this project (only one this service started)."""
    process = _changes.get(str(Path(project).resolve()).casefold())
    if process:
        process.close()
    return bool(process)


# ---- licence -------------------------------------------------------------------------------------------------

def local_appdata() -> Path:
    """The real per-user LocalAppData (agent runs may redirect the environment variable)."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
        folder = GUID(0xF1B32785, 0x6FBA, 0x4FCF, (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(out)) == 0:
            try:
                return Path(out.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(out)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def licence_file() -> Path:
    """Where the editor itself reads its licence."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Unity" / "licenses" / "UnityEntitlementLicense.xml"
    return local_appdata() / "Unity" / "licenses" / "UnityEntitlementLicense.xml"


def licence() -> dict:
    """Make the signed-in Hub licence visible to an editor started outside Hub. Copies, never moves."""
    local, target = local_appdata(), licence_file()
    sources = sorted(local.glob("Packages/UnityTechnologies.UnityHub_*/LocalCache/Local/Unity/licenses/UnityEntitlementLicense.xml"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    state = "present" if target.is_file() else "missing"
    source = sources[0] if sources else None
    if source and (not target.is_file() or source.read_bytes() != target.read_bytes()):
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        state = "synced"
    if not target.is_file() and sys.platform == "darwin" and MAC_LICENCE.is_file():
        return {"state": "present", "path": str(MAC_LICENCE), "source": None, "validUntil": None, "refreshBy": None}
    if not target.is_file():
        return {"state": "missing", "needsPerson": "Open Unity Hub, sign in, then Preferences > Licenses > Add > Get a free Personal licence."}
    text = target.read_text(encoding="utf-8", errors="replace")
    end = re.search(r"<EndDate[^>]*>([^<]+)<", text)
    update = re.search(r"<UpdateDate[^>]*>([^<]+)<", text)
    answer = {"state": state, "path": str(target), "source": str(source) if source else None,
              "validUntil": end.group(1) if end else None, "refreshBy": update.group(1) if update else None}
    if answer["refreshBy"] and answer["refreshBy"][:10] < time.strftime("%Y-%m-%d"):
        # Past its refresh date the batch editor refuses the copied licence (exit 198) although it is valid until EndDate;
        # only Hub refreshes it, online. Agents never sign in, so this is Paul's step.
        answer["state"] = "stale"
        answer["needsPerson"] = (f"Open Unity Hub once while online: the licence's refresh date ({answer['refreshBy'][:10]}) has passed, "
                               "so Unity started outside Hub refuses it until Hub refreshes it.")
    return answer


def editor() -> str | None:
    from .neyvia_gamedev import installed_editor
    return installed_editor("unity")


def version_of(exe: str | None) -> str | None:
    """The version folder Unity Hub keeps an editor in: 6000.0.30f1/Editor/Unity.exe, or on a Mac
    6000.0.30f1/Unity.app/Contents/MacOS/Unity. None for a copy that lies somewhere else on a Mac,
    or with no folder two up elsewhere."""
    if not exe:
        return None
    if sys.platform == "darwin":
        return next((part for part in reversed(Path(exe).parts) if re.fullmatch(r"\d+\.\d+\.\w+", part)), None)
    parents = Path(exe).parents
    return parents[1].name if len(parents) > 1 else None


# ---- hidden processes (fresh private desktop + kill-on-close job; ported from forge's desktop runner) ---------

class Hidden:
    def __init__(self, argv: list[str], cwd: str | None, env: dict | None, *, show: int = 0, prefix: str = "Neyvia-Unity-", private: bool = True):
        self.argv = [str(a) for a in argv]
        self.started = time.time()
        if os.name != "nt":
            self.process = subprocess.Popen(self.argv, cwd=cwd, env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.pid, self.desktop = self.process.pid, None
            return
        import ctypes as C
        from ctypes import wintypes as W
        self.C, self.W = C, W
        self.u, self.k = C.WinDLL("user32", use_last_error=True), C.WinDLL("kernel32", use_last_error=True)
        self.u.CreateDesktopW.restype = W.HANDLE
        self.k.CreateJobObjectW.restype = W.HANDLE

        class SI(C.Structure):
            _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                        ("dwX", W.DWORD), ("dwY", W.DWORD), ("dwXSize", W.DWORD), ("dwYSize", W.DWORD),
                        ("dwXCountChars", W.DWORD), ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                        ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                        ("lpReserved2", C.POINTER(W.BYTE)), ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]

        class PI(C.Structure):
            _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE), ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]

        class BL(C.Structure):
            _fields_ = [("a", C.c_longlong), ("b", C.c_longlong), ("LimitFlags", W.DWORD), ("c", C.c_size_t),
                        ("d", C.c_size_t), ("e", W.DWORD), ("f", C.c_size_t), ("g", W.DWORD), ("h", W.DWORD)]

        class EL(C.Structure):
            _fields_ = [("B", BL), ("io", C.c_ulonglong * 6), ("x", C.c_size_t * 4)]

        # private=False keeps the input desktop (for GPU frames DWM only composes there); callers keep it unseen.
        self.desktop = prefix + uuid.uuid4().hex[:16] if private else None
        self.desk = self.u.CreateDesktopW(self.desktop, None, None, 0, 0x10000000, None) if private else None
        if private and not self.desk:
            raise OSError(f"CreateDesktopW failed: {C.get_last_error()}")
        self.job = self.k.CreateJobObjectW(None, None)
        limits = EL()
        limits.B.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE: the editor and its helpers end with this run
        self.k.SetInformationJobObject(W.HANDLE(self.job), 9, C.byref(limits), C.sizeof(limits))
        si = SI()
        si.cb, si.lpDesktop, si.dwFlags, si.wShowWindow = C.sizeof(si), ("WinSta0\\" + self.desktop) if private else None, 1, show
        self.pi = PI()
        block = C.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted({**os.environ, **(env or {})}.items())) + "\0\0")
        flags = 0x08000000 | 0x00000004 | 0x00000400  # NO_WINDOW | SUSPENDED | UNICODE_ENVIRONMENT
        if not self.k.CreateProcessW(self.argv[0], C.create_unicode_buffer(subprocess.list2cmdline(self.argv)), None, None, False,
                                     flags, block, cwd, C.byref(si), C.byref(self.pi)):
            if self.desk:
                self.u.CloseDesktop(W.HANDLE(self.desk))
            raise OSError(f"CreateProcessW failed for {self.argv[0]}: {C.get_last_error()}")
        self.k.AssignProcessToJobObject(W.HANDLE(self.job), W.HANDLE(self.pi.hProcess))
        self.k.ResumeThread(W.HANDLE(self.pi.hThread))
        self.pid = int(self.pi.dwProcessId)
        self.closed = False

    def wait(self, timeout: float) -> int | None:
        if os.name != "nt":
            try:
                return self.process.wait(timeout)
            except subprocess.TimeoutExpired:
                return None
        if getattr(self, "closed", False):  # stopped from another thread: its handles are gone
            return 1
        waited = self.k.WaitForSingleObject(self.W.HANDLE(self.pi.hProcess), int(max(0, timeout) * 1000))
        if waited == 0x102:
            return None
        code = self.W.DWORD()
        self.k.GetExitCodeProcess(self.W.HANDLE(self.pi.hProcess), self.C.byref(code))
        return int(code.value)

    def alive(self) -> bool:
        return self.wait(0) is None

    def close(self):
        """End this run's job (our editor and whatever it started), never anything else."""
        if os.name != "nt":
            if self.process.poll() is None:
                self.process.kill()
            return
        if self.closed:
            return
        self.closed = True
        self.k.TerminateJobObject(self.W.HANDLE(self.job), 0)
        for handle in (self.pi.hThread, self.pi.hProcess, self.job):
            if handle:
                self.k.CloseHandle(self.W.HANDLE(handle))
        if self.desk:
            self.u.CloseDesktop(self.W.HANDLE(self.desk))


def _env() -> dict:
    local = local_appdata()
    return {"LOCALAPPDATA": str(local), "APPDATA": str(local.parent / "Roaming"), "UNITY_NOPROXY": "localhost,127.0.0.1"}


# ---- project preparation --------------------------------------------------------------------------------------

def _project(args: dict) -> Path:
    raw = str(args.get("project") or "").strip()
    if not raw:
        raise ValueError("project is required (a Unity project folder, or a new folder with create)")
    return Path(raw).expanduser().resolve()


def _is_unity(project: Path) -> bool:
    return (project / "Assets").is_dir() and ((project / "ProjectSettings").is_dir() or (project / "Packages" / "manifest.json").is_file())


def create(project: Path, kind: str) -> str:
    if project.exists() and any(project.iterdir()):
        raise ValueError(f"{project} exists and is not empty; pick a new folder or an existing Unity project")
    if kind == "forge":
        from .neyvia_forge import root as forge_root
        script = forge_root() / "scripts" / "forge.py"
        if not script.is_file():
            raise ValueError("Forge does not come with Neyvia. Use create: empty for a new Unity project, or set FORGE_ROOT to your own copy of Forge")
        done = subprocess.run([sys.executable, str(script), "new", "game", str(project), "--starter", "unity", "--no-smoke"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **_quiet())
        if done.returncode or not _is_unity(project):
            raise RuntimeError("forge new failed: " + ((done.stderr or done.stdout or "").strip()[-400:]))
        return "project created from the forge Unity starter"
    (project / "Assets").mkdir(parents=True)
    (project / "Packages").mkdir()
    (project / "Packages" / "manifest.json").write_text(json.dumps({"dependencies": {m: "1.0.0" for m in MODULES}}, indent=2) + "\n", encoding="utf-8")
    return "empty Unity project created (built-in modules only, nothing downloaded)"


def install_bridge(project: Path) -> list[str]:
    """Copy (or refresh) Neyvia's own bridge package into Packages/com.neyvia.bridge; other packages are never touched."""
    target = project / "Packages" / "com.neyvia.bridge"
    existing = target / "package.json"
    if existing.is_file() and json.loads(existing.read_text(encoding="utf-8")).get("name") not in PACKAGE_NAMES:
        raise ValueError(f"{target} holds another package; refusing to overwrite it")
    changed = []
    for source in sorted(BRIDGE.rglob("*")):
        relative = source.relative_to(BRIDGE)
        if not source.is_file() or relative.parts[0] == "OptionalTests" or source.suffix == ".md":
            continue
        dest = target / relative
        data = source.read_bytes()
        if not dest.is_file() or dest.read_bytes() != data:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            changed.append(relative.as_posix())
    manifest = project / "Packages" / "manifest.json"
    if manifest.is_file():
        value = json.loads(manifest.read_text(encoding="utf-8"))
        deps = value.setdefault("dependencies", {})
        missing = [m for m in ("com.unity.modules.imageconversion", "com.unity.modules.unitywebrequest", "com.unity.modules.jsonserialize",
                               "com.unity.modules.physics") if m not in deps]
        if missing:
            deps.update({m: "1.0.0" for m in missing})
            manifest.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
            changed.append("manifest +" + ",".join(missing))
    return changed


def project_open(project: Path) -> bool:
    """True when another Unity editor holds the project (Temp/UnityLockfile is locked)."""
    lock = project / "Temp" / "UnityLockfile"
    if not lock.is_file():
        return False
    try:
        with open(lock, "a") as held:
            if os.name != "nt":  # elsewhere a locked file still opens; each kind of lock has to be tried
                import fcntl
                for lock_with in (fcntl.flock, fcntl.lockf):
                    lock_with(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    lock_with(held, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def _quiet() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


# ---- the end-to-end change ------------------------------------------------------------------------------------

def _validate_glb(path: Path) -> dict:
    from .neyvia_gamedev import validate_asset
    if path.stat().st_size > 32 * 1024 * 1024:
        return {"valid": None, "note": "over 32 MB: not run through the Khronos validator"}
    report = validate_asset(path.parent, path, workspace=path.parent)
    return {"valid": report.get("valid"), "errors": report.get("errors", report.get("numErrors")), "sha256": report.get("sha256")}


def _sheet(frames: list[Path], out: Path) -> str | None:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    images = [Image.open(f).convert("RGB") for f in frames if f.is_file()]
    if not images:
        return None
    w, h = images[0].size
    scale = min(1.0, 640 / w)
    tw, th = int(w * scale), int(h * scale)
    cols = min(2, len(images))
    rows = (len(images) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + 22)), (18, 20, 22))
    draw = ImageDraw.Draw(sheet)
    for i, (image, path) in enumerate(zip(images, [f for f in frames if f.is_file()])):
        x, y = (i % cols) * tw, (i // cols) * (th + 22)
        sheet.paste(image.resize((tw, th)), (x, y + 22))
        draw.text((x + 6, y + 5), path.stem, fill=(220, 230, 220))
    sheet.save(out)
    return str(out)


def normalise_ops(ops) -> list[dict]:
    """One op shape for unity_change and the bridge's apply: fields may be {name: value} (numbers, bools, text, vectors)."""
    rows = []
    for op in ops or []:
        op = dict(op)
        if isinstance(op.get("fields"), dict):
            op["fields"] = [{"name": k, **({"vector": v} if isinstance(v, list) else {"value": json.dumps(v) if isinstance(v, bool) else str(v)})}
                            for k, v in op["fields"].items()]
        rows.append(op)
    return rows


def _motion(samples: list[dict]) -> list[dict]:
    rows = []
    for name in dict.fromkeys(s["path"] for s in samples):
        own = [s for s in samples if s["path"] == name]
        if len(own) < 2:
            continue
        a, b = own[0], own[-1]
        moved = sum((p - q) ** 2 for p, q in zip(a["position"], b["position"])) ** 0.5
        # Sum per-sample steps so a spin past 360 degrees or a bob that returns home still counts as motion.
        travelled = sum(sum((p - q) ** 2 for p, q in zip(x["position"], y["position"])) ** 0.5 for x, y in zip(own, own[1:]))
        turned = max(sum(abs(((p[i] - q[i]) + 180) % 360 - 180) for p, q in zip((x["rotation"] for x in own[1:]), (y["rotation"] for y in own))) for i in range(3))
        rows.append({"path": name, "samples": len(own), "seconds": round(b["t"] - a["t"], 2), "moved": round(moved, 3),
                     "travelled": round(travelled, 3), "turnedDegrees": round(turned, 1), "from": a["position"], "to": b["position"]})
    return rows


def _keep_replaced(project: Path, run: Path, scripts: list, ops: list) -> list[dict]:
    """Copy each file this change writes over with something else, so the person's own work can be put back."""
    wanted = [(script.get("path"), lambda path, script=script: path.read_bytes().decode("utf-8-sig", "replace") == script.get("source"))
              for script in scripts]
    wanted += [(op["dest"], lambda path, op=op: filecmp.cmp(path, op["source"], shallow=False)) for op in ops if op.get("op") == "import"]
    kept = {}
    for name, same in wanted:
        name = str(name or "").replace("\\", "/")  # as NeyviaJob.AssetPath reads it; what that refuses is never written
        path = project / name
        if name in kept or not name.startswith("Assets/") or "/../" in name or not path.is_file() or same(path):
            continue
        copy = run / "replaced" / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, copy)
        kept[name] = {"path": name, "earlier": str(copy)}
    return list(kept.values())


def change(root, args: dict) -> dict:
    started = time.time()
    project = _project(args)
    intent = str(args.get("intent") or "").strip()
    if not intent:
        raise ValueError("intent is required: say what the change is for")
    from .caller_paths import _holds_home
    from .neyvia_gamedev import OutsideChat, project_path
    project_path(root, project)  # before anything is written there
    ops = normalise_ops(args.get("ops"))
    for op in ops:
        if op.get("op") == "import":
            if not str(op.get("source") or "").strip():
                raise ValueError("import needs source: the file to bring into the project")
            try:  # it is copied into the project, so it follows the rule for a file this chat may read
                source = project_path(root, op["source"])
            except OutsideChat as refused:
                folder = Path(refused.folder).parent  # one question for the models that lie together, but never for a whole home or disk
                shared = refused.folder[:2] in ("\\\\", "//")  # on another computer: not looked at before the yes
                raise OutsideChat(refused.folder if not shared and _holds_home(folder) else folder, model=True) from None
            if source.suffix.lower() not in MODEL_FILES:  # of the file itself, links followed: nothing else is copied along
                raise ValueError(f"import takes a 3D model ({', '.join(sorted(MODEL_FILES))}), not {source.name}")
            if not source.is_file():
                raise ValueError(f"import source not found: {source}")
            op["source"] = str(source)
    stages, notes = [], []
    if not _is_unity(project):
        if not args.get("create"):
            raise ValueError(f"{project} is not a Unity project (needs Assets/ and ProjectSettings/ or Packages/manifest.json); pass create: forge|empty")
        notes.append(create(project, args["create"]))
        stages.append({"name": "create", "ok": True, "detail": notes[-1]})
    exe = editor()
    if not exe:
        return {"ok": False, "error": "Unity editor not found (Unity Hub > Installs), or set NEYVIA_GAMEDEV_UNITY", "needsPerson": True}
    lic = licence()
    if lic["state"] == "missing":
        return {"ok": False, "error": "No Unity licence on this PC", "needsPerson": lic["needsPerson"], "licence": lic}
    if project_open(project):
        return {"ok": False, "error": f"{project} is open in a Unity editor. Use gamedev.unity_editor/gamedev.action on that session, "
                "or close the editor first (two editors cannot open one project)."}
    bridge = install_bridge(project)
    stages.append({"name": "bridge", "ok": True, "detail": (f"{len(bridge)} files updated" if bridge else "current")})

    run = project / ".neyvia" / "unity-runs" / time.strftime("%Y%m%d-%H%M%S")
    frames = run / "frames"
    from .project_privacy import private_folder
    private_folder(project / ".neyvia")
    frames.mkdir(parents=True, exist_ok=True)
    validated = []
    for op in ops:
        if op.get("op") == "import":
            source = Path(op["source"])
            op.setdefault("dest", "Assets/Models/" + source.name)
            op.setdefault("name", source.stem)
            if source.suffix.lower() == ".glb":
                check = _validate_glb(source)
                validated.append({"source": str(source), **check})
                if check["valid"] is False:
                    return {"ok": False, "error": f"{source.name} fails the Khronos glTF validator; not loading it into Unity", "validation": check}
    play = float(args.get("play") if args.get("play") is not None else 3)
    # NeyviaJob finds an object by its whole path: a child as Parent/Child.
    track = list(args.get("track") or ["/".join(filter(None, (op.get("parent"), op["name"]))) for op in ops
                                       if op.get("op") in ("create", "import") and op.get("name")])
    job = {"intent": intent, "scene": args.get("scene") or "Assets/Scenes/Main.unity", "receipt": str(run / "receipt.json"),
           "frames": str(frames), "scripts": list(args.get("scripts") or []), "ops": ops, "playSeconds": play, "track": track,
           "width": int(args.get("width") or 960), "height": int(args.get("height") or 540), "playFrames": 3}
    replaced = _keep_replaced(project, run, job["scripts"], ops)
    (run / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")
    log = run / "editor.log"
    argv = [exe, "-batchmode", "-projectPath", str(project), "-executeMethod", "Neyvia.GameDev.NeyviaJob.Run",
            "-neyviaJob", str(run / "job.json"), "-logFile", str(log)]
    timeout = float(args.get("timeout") or 1200)
    process = Hidden(argv, str(project), _env())
    _changes[str(project).casefold()] = process
    try:
        code = process.wait(timeout)
    finally:
        _changes.pop(str(project).casefold(), None)
        process.close()
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    receipt = json.loads((run / "receipt.json").read_text(encoding="utf-8")) if (run / "receipt.json").is_file() else None
    answer = {"ok": bool(receipt and receipt.get("ok")) and code == 0, "intent": intent, "project": str(project), "exit": code,
              "timedOut": code is None, "seconds": round(time.time() - started, 1), "run": str(run), "log": str(log),
              "hidden": {"desktop": getattr(process, "desktop", None), "pid": process.pid}, "licence": lic["state"],
              "stages": stages + (receipt or {}).get("stages", [])}
    if validated:
        answer["validated"] = validated
    if replaced:
        answer["replaced"] = replaced
        answer["note"] = "Files that were already in the project had other content. Tell the person which ones, and that the earlier versions are kept."
    if receipt is None:
        # "Access token is unavailable" also appears in healthy logs; only exit 198 or the editor's own refusal is a licence failure.
        refused = code == 198 or LICENCE_ERRORS[0] in text
        errors = list(dict.fromkeys(line.strip() for line in text.splitlines() if re.search(r"error CS\d+", line)))[:10]
        # Said to a person: the exit code stays in exitCode and the log, not in the sentence.
        answer["exitCode"] = code
        answer["error"] = ("Unity refused its licence: " + (lic.get("needsPerson") or "open Unity Hub once while online, then retry.")) if refused else \
            ("compile errors before the job could start: " + errors[0]) if errors else \
            ("Unity ran out of time; its log says where it stopped" if code is None else "Unity closed before it reported back; its log says why")
        answer["compileErrors"] = errors
        (run / "result.json").write_text(json.dumps(answer, indent=2), encoding="utf-8")
        return answer
    answer.update({"scene": receipt.get("scene"), "changes": receipt.get("changes", []), "objects": receipt.get("objects", []),
                   "motion": _motion(receipt.get("samples", [])), "playedSeconds": receipt.get("playedSeconds"),
                   "playErrors": receipt.get("playErrors"), "compileErrors": receipt.get("compileErrors", []),
                   "console": [line for line in receipt.get("console", []) if not line.startswith("Log: ")][:20],
                   "frames": receipt.get("frames", []), "engineVersion": receipt.get("engineVersion")})
    seen = {sample["path"] for sample in receipt.get("samples", [])}
    lost = [name for name in dict.fromkeys(track) if name not in seen] if seen or receipt.get("playedSeconds") else []
    if lost:
        answer["notFollowed"] = lost
        answer["motionNote"] = ("Not found while the scene played, so nobody knows whether they move: " + ", ".join(map(str, lost[:20]))
                                + ". Name an object inside another one by its whole path, such as Parent/Child.")
    if receipt.get("error"):
        answer["error"] = receipt["error"]
    sheet = _sheet([Path(f) for f in receipt.get("frames", [])], run / "sheet.png")
    if sheet:
        answer["sheet"] = sheet
    full = {**answer, "receipt": receipt}
    (run / "result.json").write_text(json.dumps(full, indent=2), encoding="utf-8")
    return answer


# ---- a hidden live editor for the step-by-step bridge ---------------------------------------------------------

def _forget_closed(root, project: Path) -> list:
    if project_open(project):
        return []
    from .neyvia_gamedev import service_for
    return service_for(root).forget_closed("unity", project)


def editor_session(root, args: dict) -> dict:
    project = _project(args)
    action = args.get("action")
    key = str(project).casefold()
    with _editors_lock:
        entry = _editors.get(key)
        if entry and not entry["process"].alive():
            entry["process"].close()
            _editors.pop(key, None)
            entry = None
    from .neyvia_gamedev import handle_command, project_path
    sessions = lambda: handle_command(root, "gamedev_sessions_command", {"engine": "unity", "projectPath": str(project)})["sessions"]
    if action == "status":
        return {"ok": True, "project": str(project), "running": bool(entry), "pid": entry and entry["process"].pid,
                "desktop": entry and entry["process"].desktop, "log": entry and entry["log"], "sessions": sessions()}
    if action == "stop":
        if not entry:
            return {"ok": True, "project": str(project), "running": False, "note": "no hidden editor of ours for this project"}
        project_path(root, project)  # closing it loses what was not saved
        from .project_privacy import clear_way, private_folder
        private_folder(project / ".neyvia")
        clear_way(project / ".neyvia" / "unity-editor.stop").write_text("stop", encoding="utf-8")
        code = entry["process"].wait(60)
        entry["process"].close()
        with _editors_lock:
            _editors.pop(key, None)
        forgotten = _forget_closed(root, project)
        return {"ok": True, "project": str(project), "running": False, "exit": code, "graceful": code is not None, "forgotSessions": len(forgotten)}
    if action != "start":
        raise ValueError("action must be start, status or stop")
    project_path(root, project)  # before anything is written there
    if entry:
        return {"ok": True, "project": str(project), "running": True, "already": True, "pid": entry["process"].pid, "sessions": sessions()}
    if not _is_unity(project):
        raise ValueError(f"{project} is not a Unity project; make it with gamedev.unity_change create: forge|empty")
    exe = editor()
    lic = licence()
    if not exe or lic["state"] == "missing":
        return {"ok": False, "error": "Unity editor or licence missing", "licence": lic, "needsPerson": True}
    if project_open(project):
        return {"ok": False, "error": f"{project} is already open in a Unity editor"}
    install_bridge(project)
    _forget_closed(root, project)  # sessions left by an editor that is gone (no editor holds the project lock)
    setup = handle_command(root, "gamedev_setup_command", {"engine": "unity", "projectPath": str(project)})
    from .project_privacy import clear_way
    log = clear_way(project / ".neyvia" / "unity-editor.log")
    seconds = int(args.get("seconds") or 3600)
    argv = [exe, "-batchmode", "-projectPath", str(project), "-executeMethod", "Neyvia.GameDev.NeyviaJob.Serve",
            "-neyviaServeSeconds", str(seconds), "-logFile", str(log)]
    process = Hidden(argv, str(project), _env())
    with _editors_lock:
        _editors[key] = {"process": process, "log": str(log), "started": time.time(), "project": str(project)}
    deadline = time.time() + 240
    connected = []
    while time.time() < deadline and process.alive():
        connected = [s for s in sessions() if s.get("status") == "connected"]
        if connected:
            break
        time.sleep(2)
    if not connected:
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        refused = LICENCE_ERRORS[0] in text or process.wait(0) == 198
        errors = list(dict.fromkeys(line.strip() for line in text.splitlines() if re.search(r"error CS\d+", line)))[:5]
        return {"ok": False, "project": str(project), "running": process.alive(), "pid": process.pid, "log": str(log),
                "error": ("Unity refused its licence: " + (lic.get("needsPerson") or "open Unity Hub once while online")) if refused else
                ("compile errors: " + errors[0]) if errors else "the editor did not connect its bridge within 240 s (see log)",
                "bridgeConfig": setup.get("bridgeConfigPath")}
    return {"ok": True, "project": str(project), "running": True, "pid": process.pid, "desktop": process.desktop,
            "seconds": seconds, "log": str(log), "session": connected[0], "bridgeConfig": setup.get("bridgeConfigPath"),
            "seconds_to_connect": round(time.time() - _editors[key]["started"], 1)}


def _run_summary(path: Path) -> dict:
    try:
        row = json.loads((path / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"run": str(path), "ok": False, "finished": False, "error": "no result (still running, or the run was cut off)"}
    return {"run": str(path), "finished": True, **{key: row.get(key) for key in (
        "ok", "intent", "seconds", "stages", "changes", "frames", "sheet", "motion", "playErrors", "compileErrors", "error", "engineVersion")}}


def status(root, args: dict) -> dict:
    project = _project(args)
    runs = sorted((p for p in (project / ".neyvia" / "unity-runs").glob("*") if p.is_dir()), reverse=True)
    exe = editor()
    lic = licence() if exe else {"state": "missing"}
    with _editors_lock:
        entry = _editors.get(str(project).casefold())
    running = bool(entry and entry["process"].alive())
    try:
        from .neyvia_gamedev import handle_command
        sessions = handle_command(root, "gamedev_sessions_command", {"engine": "unity", "projectPath": str(project)})["sessions"]
    except ValueError as exc:  # outside the bridge workspace: unity_change still works, the live bridge does not
        sessions = {"error": str(exc)}
    keep = int(args.get("runs") if args.get("runs") is not None else 5)
    return {"ok": True, "project": str(project), "isUnityProject": _is_unity(project), "open": project_open(project) if _is_unity(project) else False,
            "unity": {"editor": exe, "licence": lic.get("state"), "validUntil": lic.get("validUntil"), "needsPerson": lic.get("needsPerson", False)},
            "editor": {"running": running, "pid": entry["process"].pid if running else None,
                       "desktop": entry["process"].desktop if running else None, "log": entry["log"] if running else None},
            "sessions": sessions, "runCount": len(runs), "last": _run_summary(runs[0]) if runs else None,
            "runs": [_run_summary(r) for r in runs[1:keep]]}


def _from_games_folder(root: Path, payload: dict) -> dict:
    """A bare name from the project list ("first-level") means that project in the games folder, where it was listed."""
    raw = str(payload.get("project") or "").strip()
    if not raw or Path(raw).expanduser().is_absolute():
        return payload
    from .app_desks import workspace
    places = [workspace(Path(root)) / raw, Path(root) / raw]
    return {**payload, "project": str(next((p for p in places if p.exists()), places[0]).resolve())}


def call(root, op: str, payload: dict) -> dict:
    if payload.get("project"):
        from .neyvia_gamedev import _named_path
        _named_path(root, payload["project"])  # a folder on another computer is asked about before the first look at it
    payload = _from_games_folder(root, payload)
    if op == "unity_status":
        if not str(payload.get("project") or "").strip():
            from .app_desks import unity_status as overview
            return overview(Path(root))
        return status(root, payload)
    if op == "unity_judge":
        from .app_judges import judge
        return judge(Path(root), "unity-run", {"project": str(_project(payload)), "run": payload.get("run")}, payload.get("brief"))
    if op == "unity_change":
        return change(root, payload)
    if op == "unity_editor":
        return editor_session(root, payload)
    raise ValueError("Unknown Unity operation")


if __name__ == "__main__":  # python -m grant_agent.neyvia_unity <args.json>: the same call without a service
    from .local_caller import asked_by_person
    with asked_by_person(True):  # who starts this by hand names the project
        print(json.dumps(change(Path.cwd(), json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))), indent=2))
