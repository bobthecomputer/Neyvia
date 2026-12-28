"""Project-scoped live editor bridges and durable, affinity-bound receipts.

Editors own their native scene operations; this service never simulates success.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import closing
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from .subprocess_utils import hidden_windows_subprocess_kwargs
from .state_recovery import MendingConnection, WholeRecords, database_address, open_again

ENGINES = ("unity", "roblox", "blender", "godot", "babylon")
TEXT = {"type": "string"}
DEFINITIONS = [
    ("gamedev.status", "Detect editors and read live bridge status; installation is not connection.", {}, []),
    ("gamedev.sessions", "List exact editor sessions, project, context and capabilities; optional selectors bind one native session for CL actions.", {"engine": {"type": "string", "enum": list(ENGINES)}, "projectPath": TEXT, "context": {"type": "string", "enum": ["Edit", "Play", "Client", "Server"]}}, []),
    ("gamedev.setup", "Connect a game project to its installed editor: copy Neyvia's bridge into it, or bring an earlier one up to date (files that differ are kept as copies). A project outside this chat's own needs the person's yes.", {"engine": {"type": "string", "enum": list(ENGINES)}, "projectPath": TEXT}, ["engine", "projectPath"]),
    ("gamedev.project_status", "Observe project bridge configuration and installed package hashes without exposing its capability token.", {"engine": {"type": "string", "enum": list(ENGINES)}, "projectPath": TEXT}, ["engine", "projectPath"]),
    ("gamedev.action", "Queue one native editor action on an exact session. Await it with gamedev.wait (or poll receipt); reuse requestId only for identical intent.", {"sessionId": TEXT, "action": TEXT, "args": {"type": "object"}, "requestId": TEXT}, ["sessionId", "action"]),
    ("gamedev.receipt", "Read a durable native operation receipt, including errors and elapsed time.", {"requestId": TEXT}, ["requestId"]),
    ("gamedev.wait", "Wait up to timeoutMs (default 30000) for one native request to leave queued/running while its editor polls and completes it, then return its receipt with settled and waitedMs; a request still pending at the deadline comes back unsettled (pending is not completed).", {"requestId": TEXT, "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 120000}}, ["requestId"]),
    ("gamedev.receipts", "List shared UI and bot action receipts, newest first, optionally for one exact session.", {"sessionId": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, []),
    ("gamedev.state", "Read the screen's reported selection separately from verified native bridge state.", {}, []),
    ("gamedev.asset_validate", "Validate a project-local glTF/GLB with Khronos glTF Validator; never load invalid assets.", {"path": TEXT}, ["path"]),
]
from .neyvia_game_mods import DEFINITIONS as MOD_DEFINITIONS
DEFINITIONS.extend(MOD_DEFINITIONS)
from .rea_hashlink_run import DEFINITIONS as HASHLINK_RUN_DEFINITIONS
DEFINITIONS.extend(HASHLINK_RUN_DEFINITIONS)
from .neyvia_unity import DEFINITIONS as UNITY_DEFINITIONS  # one-call Unity change + hidden live editor
DEFINITIONS.extend(UNITY_DEFINITIONS)
COMMANDS = frozenset("gamedev_" + name.split(".")[1] + "_command" for name, *_ in DEFINITIONS)
SOURCE = Path(__file__).resolve().parents[2]
PACKAGES = SOURCE / "scripts" / "gamedev"
LIVE_SECONDS = 15
ACTION_SECONDS = 180
MAX_BYTES = 32 * 1024 * 1024
_services = {}
_services_lock = threading.Lock()


def stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def service_port():
    """The port this service answers on. The app starts it with --port and records the address; the scripts for work on
    Neyvia itself set NEYVIA_WEB_PORT."""
    return urlparse(os.environ.get("NEYVIA_UI_BACKEND_URL", "")).port or int(os.environ.get("NEYVIA_WEB_PORT", "48261"))


def trusted_origin(handler):
    """A local IPC caller or this task's exact backend/UI origins, including Vite."""
    if handler.client_address[0] not in {"127.0.0.1", "::1"}:
        return False
    origin = handler.headers.get("Origin")
    if not origin:
        return not handler.headers.get("Sec-Fetch-Site")
    from .local_caller import DESKTOP_SHELL_ORIGINS, forwarded
    if origin in DESKTOP_SHELL_ORIGINS:  # the desktop app's own window
        return not forwarded(handler.headers)
    page = urlparse(origin)
    if page.scheme not in {"http", "https"} or page.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False
    allowed = {f"http://127.0.0.1:{service_port()}",
               os.environ.get("NEYVIA_GAMEDEV_UI_ORIGIN", "http://127.0.0.1:48262")}
    return origin in allowed or page.netloc.casefold() == handler.headers.get("Host", "").casefold()


MAC_FOLDERS = (Path("/Applications"), Path.home() / "Applications")
MAC_PROGRAMS = {"unity": ("Unity/Hub/Editor/*/Unity.app/Contents/MacOS/Unity", "Unity/Unity.app/Contents/MacOS/Unity"),
                "godot": ("Godot*.app/Contents/MacOS/Godot",), "blender": ("Blender*.app/Contents/MacOS/Blender",)}
# Roblox Studio exists for the Mac, but the play test drives Studio's own window the Windows way (roblox_run.py): finding
# it there would only light a button that fails.
ROBLOX_PLAYS_ON_WINDOWS = "Playing a Roblox place here works on Windows only for now. On this computer Neyvia can still check the place."


def mac_program(engine):
    """macOS: the newest copy in the Applications folders, where these programs live; None elsewhere."""
    if sys.platform != "darwin":
        return None
    newest = lambda path: [int(number) for number in re.findall(r"\d+", str(path))]
    return next((str(found) for folder in MAC_FOLDERS for pattern in MAC_PROGRAMS.get(engine, ())
                 for found in sorted(folder.glob(pattern), key=newest, reverse=True) if os.access(found, os.X_OK)), None)


def missing_editor(engine):
    """What to say when a game program is not here."""
    if engine == "roblox" and os.name != "nt":
        return ROBLOX_PLAYS_ON_WINDOWS
    return f"Install {engine}'s editor; no automatic download."


def installed_editor(engine):
    names = {"unity": ("Unity",), "godot": ("godot", "godot4", "Godot"),
             "blender": ("blender",), "roblox": ("RobloxStudioBeta",)}
    if engine == "babylon":
        return "browser"
    # Explicit process-local override also supports portable editors; no system settings.
    override = os.environ.get("NEYVIA_GAMEDEV_" + engine.upper())
    if override and Path(override).is_file():
        return str(Path(override).resolve())
    for name in names[engine]:
        found = shutil.which(name)
        if found:
            return found
    if sys.platform == "darwin":
        return mac_program(engine)
    pf = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    patterns = {"unity": (pf / "Unity/Hub/Editor", "*/Editor/Unity.exe"),
                "blender": (pf / "Blender Foundation", "Blender */blender.exe"),
                "roblox": (local / "Roblox/Versions", "*/RobloxStudioBeta.exe"),
                "godot": (pf / "Godot", "*.exe")}
    base, pattern = patterns[engine]
    found = next((str(p) for p in sorted(base.glob(pattern), reverse=True) if p.is_file()), None)
    if found or engine != "godot":
        return found
    # winget installs Godot under its package folder, not Program Files (Godot_v4.x-stable_win64.exe beside _console.exe).
    winget = local / "Microsoft/WinGet/Packages"
    hits = sorted((p for p in winget.glob("GodotEngine.GodotEngine*/Godot_v4*_win64.exe") if p.is_file()), reverse=True)
    return str(hits[0]) if hits else None


class OutsideChat(ValueError):
    """A chat named a project it may use only after the person's yes. ``model``: the place of a 3D model it wants to bring in."""
    def __init__(self, folder, *, model=False):
        super().__init__(f"{folder} is outside the project of this chat. The person can connect it on the Game Dev page, or allow it when this chat asks")
        self.folder, self.model = str(folder), model


_ALLOWED = ContextVar("neyvia_gamedev_allowed", default=())  # folders the person's yes covers during one call


def workspace_of(root):
    return Path(os.environ.get("NEYVIA_GAMEDEV_WORKSPACE") or root).resolve()


def _named_path(root, value, *, new=False):
    """(the full path a caller means, whether the caller may use it without asking). A name alone is a folder in the
    chat's project or in the game workspace; ``new``: one that does not exist yet goes into the chat's project."""
    from .browser_site_policy import current_chat
    from .caller_paths import _holds_home, chat_folder, chat_record, on_other_server
    from .cua_policy import FULL_ACCESS
    from .local_caller import ASKED_BY_PERSON
    workspace, own = workspace_of(root), chat_folder(root)
    if own and _holds_home(own):
        own = None  # a chat without a project works in the home folder; that names no game
    person = ASKED_BY_PERSON.get() is True and not current_chat()
    text = str(value or "").strip()
    if not person and on_other_server(text, lambda: [place for place in (workspace, own, *_ALLOWED.get()) if place]):
        raise OutsideChat(text)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = (own if own and (new or (own / path).exists()) else workspace) / path
    path = path.resolve()
    near = [workspace, *([own] if own else []), *map(Path, _ALLOWED.get())]
    return path, person or any(path.is_relative_to(place) for place in near) or chat_record(root).get("permissionMode") in FULL_ACCESS


def project_path(root, value, *, new=False):
    """The full path of a game project, or a file in one, that the caller may use: inside the game workspace or the chat's
    own project. The person's own window and a chat with full access may name any other folder except Neyvia's program."""
    from .caller_paths import in_program
    path, allowed = _named_path(root, value, new=new)
    if not path.is_relative_to(workspace_of(root)) and in_program(path):
        raise ValueError("That is the folder of the Neyvia program itself. Choose the folder of your game")
    if not allowed:
        raise OutsideChat(path)
    return path


def asking(service, run, what="Let this chat use the game project in {}: connect its editor, read it and change it",
           title="A chat wants to use another game project", kind="gamedev"):
    """run(), and when it needs a project outside this chat's own, the question to the person instead (or run() after a yes)."""
    try:
        return run()
    except OutsideChat as refused:
        from .browser_site_policy import current_chat
        chat, bus = current_chat(), service.owner_bus()
        key = lambda folder, kind: f"{kind}:{chat}:{os.path.normcase(str(folder))}"
        # A yes for a project covers the folders in it, and one for the whole project covers art made there.
        folder, kind = next(((place, had) for place in (Path(refused.folder), *Path(refused.folder).parents) for had in dict.fromkeys((kind, "gamedev"))
                             if chat and bus.get("grant:" + key(place, had), False)), (refused.folder, kind))
        if refused.model:
            what, title = ("Let this chat use {} for its game: bring a 3D model from there, and read and change what is in it",
                           "A chat wants to use a 3D model from another place")
        refusal = service.require_approval(key(folder, kind), what.format(folder)
                                           + (". Your answer, yes or no, counts for this chat from now on." if chat else ""),
                                           always_ask=not chat, title=title)
        if refusal:
            return refusal
        if str(folder) in _ALLOWED.get():
            raise  # the yes is there and did not open it: asking again would not either
        token = _ALLOWED.set((*_ALLOWED.get(), str(folder)))
        try:
            return asking(service, run, what, title, kind)  # one call can name a second folder, such as the model to import
        finally:
            _ALLOWED.reset(token)


def asking_first(service, prepare, run, what, title, kind):
    """run(prepare()), where only prepare() finds out what has to be asked. An answer that asks then says that nothing was
    begun, so the very same call may be made again after the yes."""
    begun = []

    def go():
        args = prepare()
        begun.append(True)
        return run(args)
    answer = asking(service, go, what, title, kind)
    if not begun and isinstance(answer, dict) and answer.get("status") == "approval_required":
        return {**answer, "executionStatus": "not_started"}
    return answer


# Where the art and forge tools write, and the project they run; what they only look at.
_MADE_IN = ("out", "folder", "project", "overlay", "sheet", "model")
_LOOKED_AT = ("image", "images", "neighbours", "path", "paths", "glb", "asset", "dir", "design")


def _full(root, value):
    from .neyvia_game_art import place
    return str(value) if Path(str(value)).expanduser().is_absolute() else str(place(value, root))


def art_paths(service, name, args, run):
    """run(args) for a tool that makes or measures game art, with its paths made full. A place to write to, and a project
    whose steps it runs, follow the rule for a game project; a picture or model to look at may also be one the files page shows."""
    from .neyvia_files_tools import guard
    root = service.bus.root

    def look(value, folder=False):
        try:
            return str(guard(root, _full(root, value), read_media=True))
        except ValueError:
            pass
        try:
            return str(project_path(root, _full(root, value)))
        except OutsideChat as refused:
            above = Path(refused.folder).parent
            if folder or above == above.parent:  # never a question about a whole disk
                raise
            raise OutsideChat(above) from None  # the question is about the folder, not about one file

    def checked():
        made = dict(args)
        for key, value in args.items():
            if not value or key == "model" and name != "forge.model3d":  # forge.critic's model is the name of one that reads
                continue
            if key == "design" and str(value).lstrip().startswith("{"):  # the shape program itself, not a file with one
                continue
            if key in _MADE_IN:
                made[key] = str(project_path(root, _full(root, value)))
            elif key in _LOOKED_AT:
                made[key] = [look(row) for row in value] if isinstance(value, list) else look(value, key == "dir")
        return made
    return asking_first(service, checked, run, "Let this chat make game art in {}: write files there and use what is in it",
                        "A chat wants to work in another folder", "gameart")


# What else a tool writes to, beside the fields that always name a result (caller_paths.WRITES).
_WRITTEN = {"documents.create": ("path",), "design.pictures.get": ("project",), "roblox.new": ("project",), "roblox.export": ("folder",),
            "roblox.tune": ("place",), "roblox.playtest": ("place",), "roblox.studio_test": ("place",), "roblox.project": ("folder",),
            "mod.filmcraft.assemble": ("project",), "mod.hyperframes.edit": ("project",),
            "mod.laya_video.inspect": ("project",), "mod.laya_video.improve": ("project",),
            "mod.laya_video.vote": ("a", "b")}  # looking at a cut renders it inside its project
# The place it writes to when the call names no ``out``.
_WITHOUT_OUT = {"roblox.build": "folder", "roblox.asset": "place", "mod.hyperframes.render": "project", "mod.hyperframes.snapshot": "project"}
_FILES_PAGE_ONLY = ("ears.make", "ears.build", "ears.capture", "ears.master", "ears.bedfit")  # these write only where the files page goes
# A command inside a craft app's run that only opens what it names. Any other one may write there.
_OPENS = frozenset({"open", "import", "insert", "place", "load", "add", "attach", "merge"})
_SAVES = frozenset({"save", "export", "write", "render", "out", "output"})


def _step(row):
    """(the words in the name of a craft command, its parameters)"""
    row = row if isinstance(row, dict) else {}
    params = row.get("params")
    return (set(re.sub(r"(?<=[a-z])(?=[A-Z])|[^A-Za-z]+", " ", str(row.get("id"))).lower().split()),
            params if isinstance(params, dict) else {})


_ART = ("art.", "forge.", "gameart.", "texture.", "vfx.")
_ASKED = ("design.", "documents.", "mod.", "ears.")  # with the families of neyvia_workspace_tools: they go through written_paths


def allowed_folders():
    return _ALLOWED.get()


def asked_about(name, args):
    """The arguments of a call that art_paths or written_paths asks the person about, by their text, before the first look."""
    if name.startswith(_ART):
        return (*_MADE_IN, *_LOOKED_AT)
    from .neyvia_workspace_tools import FAMILY_MUTABILITY
    if name.endswith(".scene_build") or not (name.startswith(_ASKED) or name in FAMILY_MUTABILITY):
        return ()
    return (*_written(name, args), *(("steps",) if name.startswith("mod.") and name.endswith(".run") else ()))


def _saves_what_it_opened(name, args):
    """Whether a craft run has a save command that names no place: it writes over the file that was opened."""
    steps = args.get("steps") if name.startswith("mod.") and name.endswith(".run") else None
    return any("save" in words and not any(isinstance(value, str) and re.search(r"[\\/.]", value) for value in params.values())
               for words, params in map(_step, steps if isinstance(steps, list) else []))


def _written(name, args):
    """The arguments of this call that name a place the tool writes to."""
    from .caller_paths import WRITES
    keys = [*WRITES, *_WRITTEN.get(name, ())]
    if not args.get("out") and not (name == "roblox.asset" and args.get("action") == "export"):
        keys.append(_WITHOUT_OUT.get(name))
    # FilmCraft saves into the project it opened, unless an output is a project of its own.
    if (name == "mod.filmcraft.run" and not any(str(out).lower().endswith(".fcproj") for out in args.get("outputs") or [])
            or _saves_what_it_opened(name, args)):
        keys.append("input")
    return [key for key in dict.fromkeys(keys) if args.get(key)]


def _leads_away(text):
    """Whether a text in a craft command is a path that can leave the folder of the run: a full one, or one with '..'."""
    if len(text) > 4000 or "\n" in text:
        return False
    if re.match(r"~[\\/]|[A-Za-z]:[\\/]|\\\\", text) or os.name == "nt" and text.startswith("//"):
        return True
    parts = text.replace("\\", "/").split("/")
    if parts[0]:
        return ".." in parts
    return os.path.isdir("/" + next(filter(None, parts), ""))  # "/about" on a page is no folder of this computer


def written_paths(service, name, args, run):
    """run(args) for any other tool that writes to a place it is given, with that place made full. It follows the rule for a
    game project. What a tool only reads is not asked about."""
    from .caller_paths import _holds_home, on_other_server
    from .neyvia_files_tools import guard
    root = service.bus.root
    if name.endswith(".scene_build"):  # it asks by itself, about a game project
        return run(args)

    def checked(value, folder=False):
        text = _full(root, value)
        if name in _FILES_PAGE_ONLY:
            guard(root, text)  # its refusal comes before a question whose yes would not help
        try:
            return str(project_path(root, text))
        except OutsideChat as refused:
            path = Path(refused.folder)
            above = path.parent
            if on_other_server(refused.folder, lambda: ()):  # asked about before the first look at it
                raise OutsideChat(path if folder or not path.suffix or above == above.parent else above) from None
            if path.is_relative_to(Path(root).resolve()):  # Neyvia's own workspace, when the games are kept elsewhere
                return str(path)
            if folder or not path.suffix or path.is_dir() or above == above.parent or _holds_home(above):
                raise
            raise OutsideChat(above) from None  # one question for the folder, not one for each file in it

    def result(key, value):
        if isinstance(value, list):
            return [result(key, row) for row in value]
        # In a mod of somebody else "output" can also be a word such as mp4.
        if not isinstance(value, str) or name.startswith("mod.") and not re.search(r"[\\/.~:]", value):
            return value
        return checked(value, key in ("project", "folder", "a", "b"))

    def inside(value):
        if isinstance(value, dict):
            return {key: inside(row) for key, row in value.items()}
        if isinstance(value, list):
            return [inside(row) for row in value]
        return checked(value) if isinstance(value, str) and _leads_away(value) else value

    def step(row):
        words, params = _step(row)
        if not params:
            return row
        opens = words & _OPENS and not words & _SAVES and not over
        only = lambda key, value: opens and not key.lower().startswith(("out", "save")) and not on_other_server(value, lambda: ())
        return {**row, "params": {key: value if only(key, value) else inside(value)
                                  for key, value in params.items()}}

    over = _saves_what_it_opened(name, args)

    def made():
        full = dict(args)
        for key in _written(name, args):
            full[key] = result(key, args[key])
        cut = args.get("source") if name == "scene.transcribe" and args.get("domain") == "video" else None
        if isinstance(cut, dict) and cut.get("project") and not cut.get("video"):  # it renders the cut inside its project first
            full["source"] = {**cut, "project": checked(cut["project"], True)}
        if name.startswith("mod.") and name.endswith(".run") and isinstance(args.get("steps"), list):
            full["steps"] = [step(row) for row in args["steps"]]
        return full
    return asking_first(service, made, run, "Let this chat work in {}: make files there, and change or replace files that are there",
                        "A chat wants to work in another folder", "writes")


def _inside(project, value):
    """A path inside one project, links followed."""
    base = Path(project).resolve()
    path = Path(str(value)).expanduser()
    path = (path if path.is_absolute() else base / path).resolve()
    if not path.is_relative_to(base):
        raise ValueError("Path must stay inside the selected project")
    return path


def _sessions_projection(rows, *, live=True, last_seen=None):
    result = []
    for row in rows:
        data = json.loads(row['data'])
        heartbeat = (last_seen or {}).get(data['sessionId'], row['last'])
        data.update(lastSeen=heartbeat, status='needs_inspection' if data.get('requiresInspection') else 'connected' if live and time.time()-heartbeat < LIVE_SECONDS else 'disconnected')
        result.append(data)
    return {'sessions': result}


def sessions_snapshot(root):
    """Observe saved bridges without creating, reconciling or starting a bridge.

    A prior process's heartbeat is retained as data; only this process's live
    service can assert a current connection.
    """
    root = Path(root).resolve()
    with _services_lock:
        owner = _services.get(str(root))
    if owner is not None:
        return owner.sessions()
    path = root / '.neyvia/gamedev/bridges.sqlite3'
    if not path.is_file():
        return {'sessions': []}
    with sqlite3.connect(database_address(path), uri=True) as db:
        db.row_factory = sqlite3.Row
        return _sessions_projection(db.execute('SELECT data,last FROM sessions'), live=False)


def validate_asset(root, path, *, workspace=None):
    """Run the real validator independently of editor bridge initialization."""
    if workspace:
        workspace = Path(workspace).resolve()
        asset = _inside(workspace, path)
    else:
        from .caller_paths import chat_folder
        try:
            asset = project_path(root, path)
        except OutsideChat as refused:
            raise OutsideChat(Path(refused.folder).parent) from None  # the question is about the folder, not about one file
        # What the file refers to is read from its own project only.
        places = [workspace_of(root), *(Path(row["projectPath"]) for row in sessions_snapshot(root)["sessions"]), chat_folder(root)]
        workspace = next((place for place in places if place and asset.is_relative_to(place)), asset.parent)
    if asset.suffix.lower() not in {'.gltf', '.glb'} or not asset.is_file():
        raise ValueError('Select an existing workspace .gltf or .glb')
    if asset.stat().st_size > MAX_BYTES:
        raise ValueError('Asset exceeds the 32 MB validation limit')
    from .tool_discovery import which
    node = which('node')
    if not node:
        from .managed_node_runtime import needs_node
        raise RuntimeError(needs_node('its file checker'))
    completed = subprocess.run([node, str(PACKAGES / 'validate-asset.cjs'), str(asset), str(workspace)], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60, check=False, **hidden_windows_subprocess_kwargs())
    if completed.returncode:
        raise RuntimeError('Asset validator failed: ' + completed.stderr[:500])
    report = json.loads(completed.stdout)
    report.update(path=str(asset), format=asset.suffix[1:], sha256=hashlib.sha256(asset.read_bytes()).hexdigest(), bytes=asset.stat().st_size)
    if report.get("valid"):
        from .scene_core.forma_asset import optional_review
        report["forma"] = optional_review(asset,workspace)
    return report


class GameDev:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.workspace = workspace_of(self.root)
        self.directory = self.root / ".neyvia/gamedev"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        # Heartbeats describe this process's live connection. Persisting every
        # poll blocks readers on disk flushes; a restart disconnects all sessions.
        self.last_seen = {}
        open_again(self.directory / "bridges.sqlite3", self.root, self._create, "The list of connected game editors was damaged. What could still be read is kept. "
                   "Connect an editor again if it is missing.", fill=WholeRecords(sessions="data", requests="data"))
        self.db = sqlite3.connect(self.directory / "bridges.sqlite3", check_same_thread=False, factory=MendingConnection)
        self.db.row_factory = sqlite3.Row
        # Old sessions are disconnected; uncertain actions must never be replayed.
        self.db.execute("UPDATE sessions SET last=0")
        for row in self.db.execute("SELECT id,data FROM requests").fetchall():
            value = json.loads(row["data"])
            if value["status"] in {"queued", "running"}:
                value.update(status="failed", error="Backend restarted during this action; inspect native state before retrying.", finishedAt=stamp())
                self.save(value)
        self.db.commit()
        self.ws_started = False
        self.ws_error = ""
        self.start_websocket()

    def _create(self):
        with closing(sqlite3.connect(self.directory / "bridges.sqlite3", timeout=15)) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, data TEXT, token TEXT, last REAL);
              CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, fingerprint TEXT, data TEXT);
              CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, project TEXT, engine TEXT);
            """)

    def safe_path(self, value, *, project=None):
        return _inside(project, value) if project else project_path(self.root, value)

    def save(self, value, fingerprint=None):
        encoded = json.dumps(value, ensure_ascii=False)
        if fingerprint:
            self.db.execute("INSERT INTO requests VALUES (?,?,?)", (value["requestId"], fingerprint, encoded))
        else:
            self.db.execute("UPDATE requests SET data=? WHERE id=?", (encoded, value["requestId"]))
        self.db.commit()

    def forget_closed(self, engine, project):
        """Drop the sessions of an editor known to be closed (its project lock is free) and fail their unfinished requests,
        so the next editor on that project is the one exact session."""
        with self.lock:
            gone = [row["id"] for row in self.db.execute("SELECT id,data FROM sessions").fetchall()
                    if json.loads(row["data"]).get("engine") == engine and json.loads(row["data"]).get("projectPath") == str(project)]
            for identity in gone:
                self.db.execute("DELETE FROM sessions WHERE id=?", (identity,))
                self.last_seen.pop(identity, None)
            for row in self.db.execute("SELECT data FROM requests").fetchall():
                value = json.loads(row["data"])
                if value.get("sessionId") in gone and value["status"] in {"queued", "running"}:
                    value.update(status="failed", error="The editor closed before this action finished; inspect native state before retrying.", finishedAt=stamp())
                    self.save(value)
            self.db.commit()
        return gone

    def issue_token(self, project, engine):
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        self.db.execute("INSERT INTO tokens VALUES (?,?,?)", (digest, str(project), engine))
        self.db.commit()
        return token

    def authorize(self, token):
        digest = hashlib.sha256(str(token).encode()).hexdigest()
        row = self.db.execute("SELECT * FROM tokens WHERE hash=?", (digest,)).fetchone()
        if not row:
            raise PermissionError("Invalid project bridge capability")
        return row

    def urls(self):
        ws_port = int(os.environ.get("NEYVIA_GAMEDEV_WS_PORT", "48263"))
        return {"httpUrl": f"http://127.0.0.1:{service_port()}", "websocketUrl": f"ws://127.0.0.1:{ws_port}"}

    def start_websocket(self):
        if self.ws_started:
            return
        self.ws_started = True
        def run():
            try:
                from websockets.sync.server import serve
                def connection(socket):
                    for message in socket:
                        try:
                            data = json.loads(message)
                            result = self.bridge(data.get("op"), data, data.get("token"))
                            socket.send(json.dumps({"ok": True, "data": result}))
                        except Exception as exc:
                            socket.send(json.dumps({"ok": False, "error": str(exc)[:500]}))
                with serve(connection, "127.0.0.1", int(os.environ.get("NEYVIA_GAMEDEV_WS_PORT", "48263")), max_size=2*1024*1024, origins=[None]) as server:
                    server.serve_forever()
            except Exception as exc:
                self.ws_error = str(exc)[:300]
        threading.Thread(target=run, name="gamedev-websocket", daemon=True).start()

    def sessions(self):
        with self.lock:
            return _sessions_projection(self.db.execute('SELECT data,last FROM sessions'), last_seen=self.last_seen)

    def status(self):
        sessions = self.sessions()["sessions"]
        engines = []
        for engine in ENGINES:
            executable = installed_editor(engine)
            active = [s for s in sessions if s["engine"] == engine]
            connected = any(s["status"] == "connected" for s in active)
            needs = [] if executable else [missing_editor(engine)]
            if engine == "unity" and executable:
                from .neyvia_unity import licence
                needs += [note for note in [licence().get("needsPerson")] if note]
            engines.append({"engine": engine, "installed": bool(executable), "executable": executable,
                            "status": "connected" if connected else "disconnected" if executable else "needs_editor",
                            "sessions": active, "needsPerson": needs})
        return {"engines": engines, **self.sessions(), "bridge": {**self.urls(), "websocketError": self.ws_error},
                "browserUrl": "/api/gamedev/browser", "browserStandaloneUrl": self.urls()["httpUrl"] + "/api/gamedev/browser"}

    def bridge_files(self, engine, project, value):
        """[(where it goes in the project, its bytes)] of this engine's bridge, for a project connected with this configuration."""
        if engine == "babylon":
            return []
        base = {"unity": project / "Packages/com.neyvia.bridge", "godot": project,
                "blender": project / ".neyvia/blender", "roblox": project / ".neyvia/roblox"}[engine]
        files = []
        for source in sorted((PACKAGES / engine).rglob("*")):
            if not source.is_file() or source.suffix == ".pyc" or "__pycache__" in source.parts:
                continue
            relative = source.relative_to(PACKAGES / engine)
            if engine == "godot" and relative.parts[0] != "addons":
                continue
            if engine == "unity" and relative.parts[0] == "OptionalTests":
                manifest = project / "Packages/manifest.json"
                dependencies = json.loads(manifest.read_text(encoding="utf-8")).get("dependencies", {}) if manifest.is_file() else {}
                if "com.unity.test-framework" not in dependencies:
                    continue
                relative = Path("Editor/Tests") / source.name.removesuffix(".template")
            data = source.read_bytes()
            if engine == "roblox" and source.suffix in {".lua", ".luau"}:
                if "]==]" in json.dumps(value):
                    raise ValueError("Project configuration contains a Lua template delimiter")
                data = data.replace(b"__NEYVIA_CONFIG_JSON__", json.dumps(value).encode())
            files.append((self.safe_path(base / relative, project=project), data))
        return files

    def setup(self, args):
        engine = args.get("engine")
        if engine not in ENGINES:
            raise ValueError("Unknown engine")
        project = self.safe_path(args.get("projectPath", ""))
        if not project.is_dir():
            raise ValueError("Select an existing project directory")
        if engine != "babylon" and not installed_editor(engine):
            raise ValueError(missing_editor(engine) if engine == "roblox" and os.name != "nt" else
                             f"{engine}'s editor is not installed. Ask the person to install it first")
        from .project_privacy import private_folder, read_plain
        config = project / ".neyvia/gamedev-bridge.json"
        self.safe_path(config, project=project)  # it gets the key of this bridge: not through a link to somewhere else
        if config.exists():
            value = json.loads(read_plain(config, follow=True))
            self.authorize(value.get("token"))
            if value.get("projectPath") != str(project) or value.get("engine") != engine:
                raise ValueError("Project already configured for another bridge")
            value.update(self.urls())  # the service may answer on another port than when the project was connected
        else:
            value = {**self.urls(), "engine": engine, "projectPath": str(project), "token": self.issue_token(project, engine)}
        package = project / "Packages/com.neyvia.bridge/package.json"
        if engine == "unity" and package.is_file():
            from .neyvia_unity import PACKAGE_NAMES
            if json.loads(package.read_text(encoding="utf-8")).get("name") not in PACKAGE_NAMES:
                raise ValueError("Preserving existing file: " + str(package))
        private_folder(config.parent)
        copies = self.bridge_files(engine, project, value)
        kept = config.parent / "bridge-before" / time.strftime("%Y%m%d-%H%M%S")
        for target, data in copies:
            if target.is_file() and target.read_bytes() == data:
                continue
            if target.exists():  # an earlier version, or one the person changed: it stays as a copy
                earlier = kept / target.relative_to(project)
                earlier.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, earlier)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        ignore = config.parent / ".gitignore"
        try:
            ignored = read_plain(ignore).decode("utf-8")
        except FileNotFoundError:
            ignored = ""
        except OSError:  # a link or a pipe the project brought: private_folder has told Git in another place
            ignored = None
        additions = [entry for entry in ("gamedev-bridge.json", "roblox/") if ignored is not None and entry not in ignored.splitlines()]
        if additions:
            ignore.write_text(ignored.rstrip() + "\n" + "\n".join(additions) + "\n", encoding="utf-8")
        if not config.exists() or json.loads(read_plain(config, follow=True)) != value:
            config.write_text(json.dumps(value, indent=2), encoding="utf-8")
        instructions = {"unity": ["Open this Unity project; the embedded editor package starts automatically."],
                        "godot": ["Enable Neyvia in Project Settings > Plugins; it adds the native Play bridge autoload.", "Run a main scene, then select its separate Play session for interaction."],
                        "blender": ["Install the project-local Blender add-on and set its bridge config path."],
                        "roblox": ["Install this project-local plugin in Studio and enable localhost HTTP requests.", "Select the exact studio_id and Edit/Client/Server context."],
                        "babylon": ["Open browserUrl in the owner's signed-in backend tab."]}[engine]
        if kept.is_dir():
            instructions = [*instructions, f"The bridge files were brought up to date. The earlier ones are kept in {kept}."]
        return {"engine": engine, "projectPath": str(project), "files": [str(t) for t, _ in copies], "bridgeConfigPath": str(config), "instructions": instructions,
                "browserUrl": "/api/gamedev/browser?project=" + __import__("urllib.parse", fromlist=["quote"]).quote(str(project))}

    def project_status(self, args):
        """Fresh configuration/package observation; installation is not connection."""
        engine = args.get('engine')
        if engine not in ENGINES:
            raise ValueError('Unknown engine')
        project = self.safe_path(args.get('projectPath', ''))
        config = project / '.neyvia/gamedev-bridge.json'
        result = {'engine': engine, 'projectPath': str(project), 'configured': False, 'files': []}
        if not config.is_file():
            return result
        from .project_privacy import read_plain
        value = json.loads(read_plain(config, follow=True))
        grant = self.authorize(value.get('token'))
        if (value.get('engine') != engine or value.get('projectPath') != str(project)
                or grant['engine'] != engine or grant['project'] != str(project)
                or any(value.get(key) != url for key, url in self.urls().items())):
            return result
        for target, expected in self.bridge_files(engine, project, value):
            if target.suffix == '.md':
                continue  # a description: an earlier one connects as well
            if not target.is_file() or target.read_bytes() != expected:
                return result
            result['files'].append({'path': str(target), 'sha256': hashlib.sha256(expected).hexdigest()})
        result['configured'] = True
        return result

    def bridge(self, op, args, token):
        with self.lock:
            grant = self.authorize(token)
            if op == "register":
                # The capability was given to this one project, so its editor needs no other permission.
                project = Path(str(args.get("projectPath") or self.workspace)).expanduser().resolve()
                if str(project) != grant["project"] or args.get("engine") != grant["engine"]:
                    raise PermissionError("Bridge capability belongs to a different engine/project")
                context = args.get("context", "Edit")
                if context not in {"Edit", "Client", "Server", "Play"}:
                    raise ValueError("Unsupported native context")
                capabilities = args.get("capabilities", [])
                if not isinstance(capabilities, list) or len(capabilities) > 30 or not all(isinstance(c, str) and len(c) < 60 for c in capabilities):
                    raise ValueError("Invalid bridge capabilities")
                if args["engine"] == "roblox" and not args.get("studio_id"):
                    raise ValueError("Roblox studio_id affinity is required")
                client_id = args.get("clientId")
                if client_id is not None:
                    if not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", client_id):
                        raise ValueError("Native clientId must be a bounded instance identity")
                    for prior in self.db.execute("SELECT id,data,token FROM sessions WHERE token=?", (grant["hash"],)):
                        previous = json.loads(prior["data"])
                        if previous.get("clientId") != client_id:
                            continue
                        if (previous["engine"] != args["engine"] or previous["projectPath"] != str(project)
                                or previous["context"] != context or previous.get("studio_id") != args.get("studio_id")
                                or previous["capabilities"] != capabilities):
                            raise ValueError("Native clientId was reused for different registration intent")
                        self.last_seen[prior['id']] = time.time()
                        return {"sessionId": prior["id"]}
                identity = uuid.uuid4().hex
                data = {"sessionId": identity, "engine": args["engine"], "projectPath": str(project), "context": context,
                        "capabilities": capabilities, "studio_id": args.get("studio_id"), "registeredAt": stamp(),
                        "environment": str(args.get("environment") or "native-editor")[:100]}
                if client_id is not None:
                    data["clientId"] = client_id
                self.db.execute("INSERT INTO sessions VALUES (?,?,?,?)", (identity, json.dumps(data), grant["hash"], time.time()))
                self.db.commit()
                self.last_seen[identity] = time.time()
                return {"sessionId": identity}
            row = self.db.execute("SELECT * FROM sessions WHERE id=?", (args.get("sessionId"),)).fetchone()
            if not row or not hmac.compare_digest(row["token"], grant["hash"]):
                raise PermissionError("Unknown session or wrong project capability")
            self.last_seen[row['id']] = time.time()
            if op == "poll":
                if json.loads(row["data"]).get("requiresInspection"):
                    return {"request": None, "needsInspection": "Inspect native state and reconnect after the timed-out action"}
                if args.get("busy") is True:
                    return {"request": None}
                pending = [json.loads(r["data"]) for r in self.db.execute("SELECT data FROM requests")]
                for value in pending:
                    if value["sessionId"] == row["id"] and value["status"] == "running":
                        state = self.receipt(value["requestId"])["status"]
                        if state == "running":
                            return {"request": None}
                        if state == "timed_out":
                            return {"request": None, "needsInspection": "Native action timed out; inspect and reconnect"}
                for value in pending:
                    if value["sessionId"] == row["id"] and value["status"] == "queued":
                        if self.receipt(value["requestId"])["status"] != "queued":
                            continue
                        value.update(status="running", startedAt=stamp())
                        self.save(value)
                        request = {k: value[k] for k in ("requestId", "action", "args")}
                        if value.get("engine") == "unity" and value["action"] == "apply" and isinstance(value["args"].get("ops"), list):
                            # The receipt keeps the caller's ops; the editor gets them in its field-list shape (same ops as unity_change).
                            from .neyvia_unity import normalise_ops
                            request["args"] = {**value["args"], "ops": normalise_ops(value["args"]["ops"])}
                        return {"request": request}
                return {"request": None}
            if op == "complete":
                value = self.receipt(args.get("requestId"))
                if value["sessionId"] != row["id"]:
                    raise PermissionError("Receipt belongs to a different native session")
                if value["status"] != "running":
                    if value["status"] in {"succeeded", "failed"} and value["status"] == args.get("status") and value.get("result") == args.get("result", {}) and value.get("error", "") == str(args.get("error", ""))[:2000]:
                        return value  # Lost response: identical completion is safe to repeat.
                    raise ValueError("Only an assigned running request can complete")
                if args.get("status") not in {"succeeded", "failed"}:
                    raise ValueError("Invalid completion status")
                result = args.get("result", {})
                if len(json.dumps(result)) > 1024*1024:
                    raise ValueError("Use paths/handles for large native results")
                value.update(status=args["status"], result=result, error=str(args.get("error", ""))[:2000], finishedAt=stamp(), elapsedMs=round((time.time()-value["createdEpoch"])*1000, 2))
                self.save(value)
                return value
            raise ValueError("Unknown bridge operation")

    def receipt(self, request_id):
        with self.lock:
            row = self.db.execute("SELECT data FROM requests WHERE id=?", (request_id,)).fetchone()
            if not row:
                raise ValueError("Unknown requestId")
            value = json.loads(row["data"])
            deadline = 660 if value.get("action") == "test" else ACTION_SECONDS
            if value["status"] in {"queued", "running"} and time.time()-value["createdEpoch"] > deadline:
                if value["status"] == "running":
                    row = self.db.execute("SELECT data FROM sessions WHERE id=?", (value["sessionId"],)).fetchone()
                    if row:
                        native = json.loads(row["data"])
                        native["requiresInspection"] = True
                        self.db.execute("UPDATE sessions SET data=? WHERE id=?", (json.dumps(native), value["sessionId"]))
                value.update(status="timed_out", error="Native editor did not finish before the deadline; inspect before retrying.", finishedAt=stamp())
                self.save(value)
            value["elapsedMs"] = value.get("elapsedMs", round((time.time()-value["createdEpoch"])*1000, 2))
            return value

    def wait(self, request_id, timeout_ms=30000):
        """Poll one request's receipt until the editor settles it or the deadline passes. Never holds the service lock
        while sleeping, so the editor's own poll and complete calls go through meanwhile."""
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 100 <= timeout_ms <= 120000:
            raise ValueError("timeoutMs must be an integer from 100 to 120000")
        started = time.monotonic()
        while True:
            value = self.receipt(request_id)
            settled = value["status"] not in {"queued", "running"}
            if settled or time.monotonic() - started >= timeout_ms / 1000:
                return {**value, "settled": settled, "waitedMs": round((time.monotonic() - started) * 1000, 2)}
            time.sleep(0.1)

    def receipts(self, args):
        limit = args.get("limit", 40)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Receipt limit must be an integer from 1 to 200")
        rows = self.db.execute("SELECT id,data FROM requests ORDER BY rowid DESC").fetchall()
        ids = [row["id"] for row in rows if not args.get("sessionId") or json.loads(row["data"])["sessionId"] == args["sessionId"]]
        return {"receipts": [self.receipt(identity) for identity in ids[:limit]]}

    def action(self, args):
        with self.lock:
            identity = args.get("requestId") or uuid.uuid4().hex
            if not isinstance(identity, str) or not 1 <= len(identity) <= 128:
                raise ValueError("requestId must be 1–128 characters")
            intent = json.loads(json.dumps({k: args.get(k, {} if k == "args" else "") for k in ("sessionId", "action", "args")}))
            fingerprint = hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest()
            old = self.db.execute("SELECT fingerprint FROM requests WHERE id=?", (identity,)).fetchone()
            if old:
                if old["fingerprint"] != fingerprint:
                    raise ValueError("requestId already belongs to a different action")
                return self.receipt(identity)
            session = next((s for s in self.sessions()["sessions"] if s["sessionId"] == args.get("sessionId")), None)
            if not session or session["status"] != "connected":
                raise ValueError("Select a connected editor session")
            if args.get("action") not in session["capabilities"]:
                raise ValueError("Native session does not support this action/context")
            if not isinstance(intent["args"], dict) or len(json.dumps(intent)) > 1024*1024:
                raise ValueError("args must be a bounded object")
            engine = session["engine"]
            self.safe_path(session["projectPath"])
            for key in ("path", "outputPath", "assetPath", "scriptPath"):
                raw = intent["args"].get(key)
                if not raw or engine == "roblox":
                    continue  # Roblox paths are Instance paths, not filesystem paths.
                if engine == "unity" and key == "path" and not (raw.replace("\\", "/").startswith("Assets/") or Path(raw).is_absolute()):
                    continue  # Unity object hierarchy paths stay native.
                local = raw.removeprefix("res://") if engine == "godot" else raw
                resolved = self.safe_path(local, project=session["projectPath"])
                if engine == "godot":
                    intent["args"][key] = "res://" + resolved.relative_to(Path(session["projectPath"])).as_posix()
                elif engine == "unity":
                    intent["args"][key] = resolved.relative_to(Path(session["projectPath"])).as_posix()
                else:
                    intent["args"][key] = str(resolved)
            if intent["args"].get("context", session["context"]) != session["context"]:
                raise ValueError("Action context differs from the selected native session")
            if intent["args"].get("studio_id", session.get("studio_id")) != session.get("studio_id"):
                raise ValueError("Action studio_id differs from the selected Studio")
            if args.get("action") == "load_asset":
                asset = intent["args"].get("path") or intent["args"].get("assetPath")
                check_path = self.safe_path(str(asset).removeprefix("res://"), project=session["projectPath"]) if asset else None
                if not check_path or not validate_asset(self.root, check_path, workspace=session["projectPath"])["valid"]:
                    raise ValueError("Asset must pass validation before engine load")
            value = {**intent, "requestId": identity, "receiptId": identity, "engine": session["engine"], "context": session["context"],
                     "studio_id": session.get("studio_id"), "status": "queued", "result": {}, "createdAt": stamp(), "createdEpoch": time.time()}
            self.save(value, fingerprint)
            return value

    def validate(self, path):
        return validate_asset(self.root, path)


def service_for(root):
    key = str(Path(root).resolve())
    with _services_lock:
        if key not in _services:
            _services[key] = GameDev(root)
        return _services[key]


def handle_command(root_or_backend, command, payload):
    # pathlib.Path.root is the drive root ("\\"), not an owning backend root.
    # Native gateway callers pass Path; treating it as a backend loses affinity.
    root = root_or_backend if isinstance(root_or_backend, (str, Path)) else root_or_backend.root
    if command not in COMMANDS:
        raise ValueError("Unknown game-dev command")
    expected = payload.get("_expectedStateRoot")
    if expected and Path(expected).resolve() != Path(root).resolve():
        raise ValueError("Game-dev service belongs to a different state root")
    op = command[len('gamedev_'):-len('_command')]
    if op == 'sessions':
        observed = sessions_snapshot(root)
        if payload.get('projectPath'):
            selected = str(_named_path(root, payload['projectPath'])[0])  # only compared, so it needs no permission
        else:
            selected = None
        return {'sessions': [row for row in observed['sessions']
                if (not payload.get('engine') or row['engine'] == payload['engine'])
                and (not selected or row['projectPath'] == selected)
                and (not payload.get('context') or row['context'] == payload['context'])]}
    if op == 'asset_validate':
        return validate_asset(root, payload.get('path'))
    if op in {'unity_change', 'unity_editor', 'unity_status', 'unity_judge'}:  # long hidden editor runs; outside the service lock
        from .neyvia_unity import call as unity_call
        return unity_call(root, op, payload)
    if op in {'hashlink_run', 'hashlink_observe'}:
        from .rea_hashlink_run import hashlink_run
        workspace = workspace_of(root)
        return hashlink_run(workspace, {**payload, **({'operation': 'observe'} if op == 'hashlink_observe' else {})})
    if op in {'mod_inspect', 'mod_pack', 'mod_target', 'mod_create', 'mod_verify', 'mod_sandbox', 'mod_run', 'mod_receipt', 'mod_film'}:
        from .neyvia_game_mods import call as mod_call
        workspace = workspace_of(root)
        return mod_call(workspace, op, payload)
    service = service_for(root)
    if op == 'wait':  # outside the service lock: the editor completes the request while this waits
        return service.wait(payload.get("requestId"), payload.get("timeoutMs", 30000))
    with service.lock:
        op = command[len("gamedev_"):-len("_command")]
        if op == "status":
            return service.status()
        if op == "project_status":
            return service.project_status(payload)
        if op == "sessions":
            return service.sessions()
        if op == "setup":
            return service.setup(payload)
        if op == "action":
            return service.action(payload)
        if op == "receipt":
            return service.receipt(payload.get("requestId"))
        if op == "receipts":
            return service.receipts(payload)
        if op == "state":
            from .ui_command_bus import bus_for
            return {"ui": bus_for(root).get("app:game-dev"), "sessions": service.sessions()["sessions"]}
        return service.validate(payload.get("path"))


def report_state(root, state, client):
    from .ui_command_bus import bus_for
    if not isinstance(state, dict) or len(json.dumps(state)) > 65536:
        raise ValueError("Game Dev screen state must be a bounded object")
    tab = state.get("tab")
    if tab not in {*ENGINES, "assets"}:
        raise ValueError("Unknown Game Dev screen tab")
    picked = state.get("picked", {})
    if not isinstance(picked, dict) or not all(key in ENGINES and isinstance(value, str) and len(value) <= 128 for key, value in picked.items()):
        raise ValueError("Invalid Game Dev screen selection")
    value = {"tab": tab, "picked": picked, "clientId": str(client)[:128], "observedAt": stamp(), "source": "ui"}
    bus_for(root).put("app:game-dev", value)
    return {"ok": True, "state": value}


def call(service, name, args):
    return asking(service, lambda: handle_command(service.backend or service.bus.root, "gamedev_" + name.split(".")[1] + "_command", args))


def forward_command(root, name, payload, *, window=False):
    from .connected_sessions.forward import forward_connected_command
    return forward_connected_command(root, name, payload, window=window)


def serve_http(backend, handler, parsed, method):
    service = service_for(backend.root)
    # Neyvia's own scene page works in every project that is connected already, wherever that lies.
    with service.lock:
        connected = tuple(row["project"] for row in service.db.execute("SELECT DISTINCT project FROM tokens"))
    token = _ALLOWED.set(connected)
    try:
        _serve_http(service, backend, handler, parsed, method)
    finally:
        _ALLOWED.reset(token)


def _serve_http(service, backend, handler, parsed, method):
    from .web_backend import _json_response, _read_json_body
    try:
        if parsed.path.startswith("/api/gamedev/bridge/"):
            if method != "POST" or handler.client_address[0] not in {"127.0.0.1", "::1"}:
                raise PermissionError("Editor bridges accept localhost POST only")
            from .local_caller import forwarded
            if not trusted_origin(handler) or forwarded(handler.headers):  # an editor is on this computer, never behind a proxy
                raise PermissionError("Bridge request origin is not this local app/proxy")
            token = handler.headers.get("Authorization", "").removeprefix("Bearer ")
            with service.lock:
                service.authorize(token)
            if not 0 <= int(handler.headers.get("Content-Length", "0")) <= 2 * 1024 * 1024:
                raise ValueError("Bridge request exceeds 2 MB")
            body = _read_json_body(handler)
            result = service.bridge(parsed.path.rsplit("/", 1)[-1], body, token)
            _json_response(handler, 200, {"ok": True, "data": result})
            return
        from . import page_tickets
        query = parse_qs(parsed.query)
        session = backend.authenticated_session(handler)
        owner = bool(session) and str(session.get("username", "")).casefold() == backend.username.casefold()
        # The scene's own page has no sign-in inside the desktop window. Its key opens that one project's scene and no more.
        scene = "" if parsed.path == "/api/gamedev/browser" else page_tickets.scene_of(
            backend, handler.headers.get("X-Neyvia-Scene") or (query.get("scene") or [""])[0])
        if not owner and not scene:
            raise PermissionError("The PC owner's authenticated session is required")

        def in_scene(path):
            if scene and not path.is_relative_to(scene):
                raise PermissionError("This 3D scene belongs to another project. Load the scene again")
            return path
        if parsed.path == "/api/gamedev/browser" and method == "GET":
            from .web_backend import _html_response
            project = service.safe_path((query.get("project") or [str(service.workspace)])[0])
            setup = service.setup({"engine": "babylon", "projectPath": str(project)})
            from .local_caller import DESKTOP_SHELL_ORIGINS
            config = json.loads(Path(setup["bridgeConfigPath"]).read_text(encoding="utf-8"))
            key = page_tickets.scene_key(backend.root, project, backend._presented_session_token(handler))
            config.update(scene=key, windows=sorted(DESKTOP_SHELL_ORIGINS))
            html = (PACKAGES / "browser.html").read_text(encoding="utf-8").replace("__NEYVIA_CONFIG_JSON__", json.dumps(config).replace("<", "\\u003c"))
            html = html.replace("__NEYVIA_SCENE_KEY__", key)
            _html_response(handler, 200, html, frame_options="SAMEORIGIN")
            return
        if parsed.path == "/api/gamedev/asset" and method == "GET":
            asset = in_scene(service.safe_path((query.get("path") or [""])[0]))
            # Only validated glTF payloads and their bounded local buffers are served.
            if asset.suffix.lower() not in {".glb", ".gltf", ".bin", ".png", ".jpg", ".jpeg"} or not asset.is_file() or asset.stat().st_size > MAX_BYTES:
                raise ValueError("Unsupported asset resource")
            data = asset.read_bytes()
            handler.send_response(200)
            handler.send_header("Content-Type", "model/gltf-binary" if asset.suffix == ".glb" else "application/octet-stream")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        if parsed.path == "/api/gamedev/browser-state" and method == "GET":
            project = in_scene(service.safe_path((query.get("project") or [str(service.workspace)])[0]))
            saved = service.safe_path(project / ".neyvia/scene.babylon", project=project)
            if saved.is_file():
                if saved.stat().st_size > MAX_BYTES:
                    raise ValueError("Persisted scene exceeds 32 MB")
                data = saved.read_bytes()
                _json_response(handler, 200, {"ok": True, "data": {"scene": json.loads(data), "sha256": hashlib.sha256(data).hexdigest()}})
            else:
                _json_response(handler, 200, {"ok": True, "data": {"scene": None, "sha256": None}})
            return
        if parsed.path == "/api/gamedev/browser-save" and method == "POST":
            import base64
            if not trusted_origin(handler):
                raise PermissionError("Scene writes require the owner's local app origin")
            if not 0 <= int(handler.headers.get("Content-Length", "0")) <= 44 * 1024 * 1024:
                raise ValueError("Scene export request exceeds its bounded size")
            body = _read_json_body(handler)
            project = in_scene(service.safe_path(body.get("projectPath", "")))
            asset = service.safe_path(body.get("path", ""), project=project)
            if asset.suffix.lower() not in {".glb", ".babylon"}:
                raise ValueError("Browser export supports GLB or Babylon scene only")
            data = base64.b64decode(body.get("data", ""), validate=True)
            if len(data) > MAX_BYTES:
                raise ValueError("Export exceeds 32 MB")
            expected = body.get("expectedSha256")
            if asset.exists() and (not expected or hashlib.sha256(asset.read_bytes()).hexdigest() != expected):
                raise ValueError("Existing export needs its current expectedSha256")
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(data)
            _json_response(handler, 200, {"ok": True, "data": {"path": str(asset), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}})
            return
        if parsed.path == "/api/gamedev/browser-action" and method == "POST":
            # The buttons of the scene's own page: what the person presses there, for the scene that page shows.
            from .neyvia_browser import from_person
            if not from_person(handler):
                raise PermissionError("Press this in Neyvia's own window")
            body = _read_json_body(handler)
            shown = next((row for row in service.sessions()["sessions"] if row["sessionId"] == body.get("sessionId")), None)
            if not shown or shown["engine"] != "babylon":
                raise ValueError("This 3D scene is not connected any more. Load the scene again")
            in_scene(Path(shown["projectPath"]).resolve())
            result = handle_command(backend, "gamedev_action_command", {name: body[name] for name in ("sessionId", "action", "args") if name in body})
            _json_response(handler, 200, {"ok": True, "data": result})
            return
        if parsed.path.startswith("/api/gamedev/static/") and method == "GET":
            name = parsed.path.rsplit("/", 1)[-1]
            allow = {"babylon.js", "babylonjs.loaders.min.js", "babylonjs.serializers.min.js", "scene-runtime.js"}
            if name not in allow:
                raise ValueError("Unknown runtime resource")
            path = PACKAGES / ("vendor" if name != "scene-runtime.js" else "") / name
            data = path.read_bytes()
            handler.send_response(200)
            handler.send_header("Content-Type", "text/javascript")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        raise ValueError("Unknown game-dev route")
    except PermissionError as exc:
        _json_response(handler, 403, {"ok": False, "error": str(exc)})
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        _json_response(handler, 400, {"ok": False, "error": str(exc)[:500]})
