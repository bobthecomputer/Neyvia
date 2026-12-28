"""A relative path in a tool call means the caller's own folder (15 Dec 2026).

Nothing failed more often in the failed-call log than "shots/menu.png": the service read it beside Neyvia instead of in
the folder the agent works in. The service knows that folder (a pack sends its cwd, a Claude Code chat has its saved
one, a native chat has its workspace), so the path is made full once, where a call enters: the Claude Code mod and the
packs, the owner route, a native worker's gateway, and the CL host for calls inside a program.

For an input: the caller's folder when the file is there, else Neyvia's own folder when it is there (calls that worked
before keep working), else the caller's folder, so the tool's "not found" names the place that was looked in. For an
output that does not exist yet the caller's folder wins. Only the spelling of the path changes: the tool's own read and
write scope checks then judge the full path, and `..` is already worked out when they see it.
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Iterable

CALLER_FOLDER: ContextVar[str | None] = ContextVar("neyvia_caller_folder", default=None)
FULL_ACCESS_CALL: ContextVar[bool] = ContextVar("neyvia_full_access_call", default=False)  # a gateway with Full access is calling

# Fields that always hold a file or folder to read, and fields that hold a place to write.
READS = frozenset({"path", "paths", "file", "files", "input", "inputs", "image", "images", "video", "audio", "place", "planPath", "manifestPath",
                   "styleReference", "screenshot", "voice", "bed", "before", "after", "dir", "modPath", "packagePath"})
WRITES = frozenset({"out", "output", "outputs", "outputPath", "outputDir"})
# Fields that may also hold a name, an id or a place word ("openverse"): a path only when it is there.
MAYBE = frozenset({"folder", "project", "projectPath", "source", "sources", "reference", "candidate", "report", "cwd", "repo", "roots", "model"})
# With one of these set, the tool reads its other paths from there itself.
ANCHORS = ("project", "projectPath", "sandboxPath", "folder")
# Here the project only says where the result goes; the pictures to read are the caller's.
NOT_ANCHORED = frozenset({"neyvia.image.assets"})
# One tool, one direction: the other end is on another PC, or the field's name means a file in this tool only.
ONLY = {"neyvia.image.composite": {"edit": "read"}, "neyvia.image.directions": {"screens": "read"},
        "neyvia.image.export": {"path": "write"},
        "neyvia.files.move": {"from": "read", "to": "write"}, "neyvia.devices.files.send": {"from": "read"},
        "neyvia.devices.files.fetch": {"to": "write"}}
# Paths that are not files in the caller's folder: inside the workspace, repository, notes folder or another PC by
# definition, or written only inside Neyvia's own folder.
ELSEWHERE = ("workspace.", "context.", "codex.", "semantic.", "experience.", "orchestration.", "nas.", "lab.", "laya.", "preview.", "video.digest",
             "neyvia.work.", "neyvia.agents.", "neyvia.impact", "neyvia.modules.", "neyvia.manual.", "neyvia.memory.", "neyvia.notes.",
             "neyvia.devices.", "neyvia.session.", "neyvia.folder.resolve", "neyvia.design.pictures", "neyvia.motion.", "neyvia.cloud.",
             "neyvia.rea.evidence_export", "neyvia.rea.hashlink", "neyvia.gamedev.hashlink", "neyvia.gamedev.mod_", "neyvia.roblox.receipt",
             "neyvia.research.receipt")
_INSIDE = re.compile(r"\brelative\b|inside the (?:active |selected )?(?:workspace|project)", re.I)
_FULL = re.compile(r"^(?:[A-Za-z]:|[\\/]|~|[A-Za-z][\w+.-]*:)")
REPO = Path(__file__).resolve().parents[2]


@contextmanager
def full_access_call(full: bool):
    """Tells the inner layers of a call that its gateway has Full access; a nested one with less access takes it away again."""
    token = FULL_ACCESS_CALL.set(full)
    try:
        yield
    finally:
        FULL_ACCESS_CALL.reset(token)


@contextmanager
def calling_from(folder: Any):
    """Everything called inside reads a relative path from this folder."""
    token = CALLER_FOLDER.set(str(folder) if folder else None)
    try:
        yield
    finally:
        CALLER_FOLDER.reset(token)


def chat_record(root: Any) -> dict:
    """What Neyvia itself recorded about the chat that is acting now (its project folder, its access), or {}."""
    from .browser_site_policy import current_chat
    from .cua_policy import _chat_record
    from .native_access import own_state_root
    from .neyvia_agentview import AGENT_CLIENT
    chat = current_chat()
    store = own_state_root() or os.environ.get("NEYVIA_UI_STATE_ROOT") or root
    return _chat_record(store, {"app": (AGENT_CLIENT.get() or {}).get("app"), "chatId": chat}) if chat else {}


def chat_folder(root: Any) -> Path | None:
    """The project folder of the acting chat: the recorded one, else the folder its call came from."""
    named = chat_record(root).get("workspaceRoot") or CALLER_FOLDER.get()
    return Path(str(named)).expanduser().resolve() if named else None


def chat_project(root: Any) -> Path | None:
    """The acting chat's own project, for a tool whose own place is Neyvia's data folder: it may look at files there as well.
    None for a chat that works in the whole home folder, or in a folder that holds it: that is no project."""
    folder = chat_folder(root)
    return None if folder is None or folder == Path(root).resolve() or _holds_home(folder) else folder


def work_folder(service: Any, session_id: Any = "", *, person: bool = False) -> Path:
    """The folder where work that goes on by itself is done: one rule for Autopilot, routines, timers and the list.

    It is the project of the chat the work was started from; a chat without a project has its own private folder. When an
    agent starts it, that is the agent's own chat, whichever chat the call names; ``person`` is the person's own click, where
    it is the chat they clicked in. Only work of no chat at all is done in Neyvia's data folder. When a chat's folder cannot
    be found, nothing starts: the work never moves to a place where the person would not look for it.
    """
    root = Path(service.bus.root).resolve()
    folder = None if person else chat_folder(root)
    if folder is None and not person:
        from .browser_site_policy import current_chat
        if own := current_chat():  # known by its id alone: its turn left no folder, its app may know it
            folder = _folder_of_chat(service, own)
    if folder is None and session_id:
        folder = _folder_of_chat(service, str(session_id))
    if folder is None:
        return root
    return standing_folder(folder)


def standing_folder(folder: Any) -> Path:
    """This work folder, or a plain refusal when it is gone (a project that was moved, a disk that is not connected)."""
    folder = Path(str(folder)).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError(f"The folder this chat works in is not here any more: {folder.name or folder}. Nothing was started. "
                         "Put it back, or choose another folder for this chat, and start again.")
    return folder


def _folder_of_chat(service: Any, session_id: str) -> Path | None:
    """The folder a saved chat works in, or None when the id names no chat that Neyvia could know."""
    from .connected_sessions.projectless import home
    from .connected_sessions.registry import ConnectedError, make_session_id, parse_session_id
    known = parse_session_id(session_id) is not None
    if not known and not re.fullmatch(r"conversation_[0-9a-f]{32}", session_id) or not hasattr(service, "broker"):
        return None  # no chat's id, or a bare service without chats
    try:
        broker = service.broker()
        if not known:
            session_id = make_session_id("neyvia", broker.host["deviceId"], session_id)
        named = broker.session_cwd(session_id)
    except (ConnectedError, RuntimeError) as exc:
        # Its app cannot be asked now (it is starting, or was removed): the chat's last turn says where it worked.
        named = (broker.latest_run(session_id) or {}).get("workspaceRoot") if isinstance(exc, ConnectedError) else None
        if not named:
            raise ValueError("Neyvia could not find out which folder this chat works in, so nothing was started. "
                             + str(exc)) from exc
    return Path(str(named)) if named else Path(home(service.bus.root, parse_session_id(session_id)[0], "chat:" + session_id))


def in_program(path: Path) -> bool:
    """Whether a full path lies in the folder Neyvia itself runs from, however its name is written."""
    from .neyvia_files_tools import _contains
    return _contains(REPO, path / "inside")


def results_folder(root: Any, kind: str, label: str = "") -> Path:
    """Where a tool puts its files when the call names no place: .neyvia/<kind>/<time> in the chat's project, else in
    Neyvia's data folder. Never in the program folder: an update replaces it, and on a Mac a file there breaks the app."""
    from .project_privacy import private_folder
    name = time.strftime("%Y%m%d-%H%M%S") + ("-" + re.sub(r"[^\w -]+", "-", label)[:60] if label else "")
    folder = chat_folder(root)
    if folder and folder.is_dir() and not _holds_home(folder) and not in_program(folder):
        private_folder(folder / ".neyvia")
    else:
        folder = Path(root).resolve()
    return folder / ".neyvia" / kind / name


def leaves_folder(name: Any) -> bool:
    """A name from a web address that would leave the folder it is joined to, judged by its text alone."""
    shape = PureWindowsPath(str(name))
    return bool(shape.drive or shape.root or ".." in shape.parts)


# What a page is made of, by content type and by name. Any other file beside it is shown or offered, never read by its script.
_PAGE_PARTS = ("text/html", "text/css", "text/javascript", "image/", "font/", "audio/", "video/")
_PAGE_DATA = frozenset(""".js .mjs .map .wasm .json .jsonl .geojson .topojson .webmanifest .csv .tsv .txt .md .xml .vtt .srt .m3u8 .mpd .m4s
    .ico .cur .avif .webp .apng .woff .woff2 .ttf .otf .eot .glb .gltf .bin .obj .mtl .stl .ply .fbx .dae .usdz .hdr .exr .ktx .ktx2 .basis
    .drc .dds .tga .glsl .vert .frag .wgsl .atlas .fnt .skel .tmx .tsx .ldtk .lottie .riv .splat .data .mem .pck .unityweb
    .arrow .parquet .npy .onnx .ndjson .graphql .gql .jsx .vue .svelte .less .scss .sass .styl .hbs .handlebars .mustache .ejs .njk .tmpl .gpx .kml .pbf .pmtiles
    .pgn .pdb .cif .sdf .mol .mol2 .xyz .musicxml .mxl .abc .sf2 .sf3 .3mf .step .stp .usda .usdc .bvh .vrm .vox .pcd .ifc""".split())
_PAGE_FILES = frozenset({"openapi.yaml", "openapi.yml", "swagger.yaml", "swagger.yml"})  # what an API page shows
# Read against the path below the page's folder. "locales/en/auth.json" and "secret-garden.json" are ordinary page data.
_SIGN_IN_NAME = re.compile(
    r"^(?:auth|token|cookies?|oauth|2fa|t?otp)\.[^/]*$|^logins?\.(?:txt|csv)$|^(?:logins\.json|keys?\.txt)$"
    r"|(?:^|/)local\.settings\.json$|\.tfvars\.json$|token[ _-]?cache|storage[ _-]?state\."
    r"|(?:^|[ _./-])(?:secrets?(?:[ _-]?(?:key|token)s?)?|mdp|(?:access|refresh|api|auth|bearer|id|github|gitlab|google|slack|session)[ _-]?tokens?)\.[^/]*$"
    r"|(?:^|[ _./-])(?:key[ _-]?store|(?:ssh|gcp|sa|aws|azure|firebase|openai|anthropic|stripe)[ _-]?key)[^/]*$"
    r"|(?:passw(?:or)?d|passw[o\u00f6]rt|kennw[o\u00f6]rt|mots?[ _-]?de[ _-]?passe|contrase[n\u00f1]a|credential|client[ _-]?secret|adminsdk"
    r"|(?:api|private)[ _-]?key|service[ _-]?account|mnemonic|seed[ _-]?phrase|(?:recovery|backup)[ _-]?(?:code|key)"
    r"|codes?[ _-]de[ _-](?:secours|r[e\u00e9]cup)|(?:bitwarden|lastpass|keepass|dashlane)[^/]*export)[^/]*$")
_TRANSLATION = re.compile(r"(?:^|/)(?:locales?|lang|i18n|translations?)/")


def _plain_name(part: str) -> str:
    """A name as the disk compares it. A Mac opens "passwords.txt" for "pa\u00dfwords.txt" too, and older Mac disks leave out
    signs that nobody sees, so a rule that reads the asked name must see through both."""
    shown = "".join(char for char in unicodedata.normalize("NFD", part) if unicodedata.category(char) != "Cf")
    return unicodedata.normalize("NFC", shown.casefold())


def closed_to_page(base: Path, target: Path, kind: str) -> bool:
    """A file a page in ``base`` must not get, although it lies beside or below the page.

    A page can come from anywhere, its script can ask for any name and can send on what it reads. So hidden files, keys
    and sign-ins stay closed. In the home folder, or one that holds it, a subfolder belongs to the person and not to the
    page, except the ``<page>_files`` a browser saves with a page. ``target`` is the file with links followed, ``kind``
    its content type.
    """
    from .neyvia_files_tools import _hidden
    from .project_files import _blocked_name
    parts = target.relative_to(base).parts
    plain = [_plain_name(part) for part in parts]
    if any(_blocked_name(part) in {"credential_or_secret", "protected_metadata"} for part in plain):
        return True
    if os.name == "nt" and any(":" in part for part in parts):  # "a.json::$DATA" is a.json under a name no rule knows
        return True
    name = "/".join(plain)
    if not kind.startswith(_PAGE_PARTS) and not _TRANSLATION.search(name) and _SIGN_IN_NAME.search(name):
        return True
    if len(parts) > 1 and _holds_home(base):
        page, saved, rest = parts[0].rpartition("_files")
        if not saved or rest or not any((base / (page + suffix)).is_file() for suffix in (".html", ".htm")):
            return True
    if len(parts) == 1 and kind.startswith("text/html"):  # the page itself opens by whatever name the person gave it
        return False
    here = base
    try:
        for part, shown in zip(parts, plain):
            if shown == "node_modules":  # packages are public, and pnpm keeps them in a folder named .pnpm
                return False
            here = here / part
            if shown.startswith(".") or _hidden(here, here.stat()):
                return True
    except OSError:
        return True
    return False


# What Neyvia keeps for itself in the folder an agent works in: its idea notes, what it learned about cards, and its brief
# of the request. A project may have an "intent" folder too, so only the names Neyvia writes there count.
_OWN_NOTES = re.compile(r"\.neyvia/(?:idea-atlas|card-sense)/.+|intent/(?:(?:turns/)?[0-9a-f]{64}\.json|metrics\.jsonl"
                        r"|\.harness-job-mutation-[0-9a-f]+\.guard|drafts/[0-9a-f]{32}/.+)")


def own_note(name: str) -> bool:
    """Whether this file, named from the top of an agent's folder with "/", is Neyvia's own and not the agent's work."""
    return bool(_OWN_NOTES.fullmatch(name.replace("\\", "/")))


def _holds_home(folder: Path) -> bool:
    """The home folder, one that holds it or a whole disk, compared as places: "/users/me" is "/Users/me" on a Mac."""
    if folder.parent == folder:
        return True
    home = Path.home().resolve()
    for place in (home, *home.parents):
        try:
            if os.path.samefile(place, folder):
                return True
        except OSError:
            continue
    return False


def page_may_read(target: Path, kind: str) -> bool:
    """Whether a page's own script may read this file: a document or a database beside the page is no part of it."""
    name = target.name.lower().removesuffix(".gz").removesuffix(".br")
    return kind.startswith(_PAGE_PARTS) or os.path.splitext(name)[1] in _PAGE_DATA or name in _PAGE_FILES


def on_other_server(value: Any, places: Callable[[], Iterable[Any]], *, windows: bool = os.name == "nt") -> bool:
    """``value`` is a ``\\\\server\\share`` path outside every allowed place, judged by its text alone.

    Ask before the first look-up. On Windows, only asking whether such a path exists already signs in to that server with
    the person's Windows account. A project on a network share is one of the places and keeps working.
    """
    text = str(value or "").strip().strip('"').strip().replace("/", "\\")  # some tools take a path in quotes
    if text.startswith("\\??\\"):
        text = "\\\\?\\" + text[4:]  # Windows' other spelling of the same prefix
    if not windows or not text.startswith("\\\\"):
        return False
    if text[2:4] in {"?\\", ".\\"}:
        # \\.\C:\x is this computer's own drive, but there ".." leads out of the drive and the share:
        # \\.\C:\..\UNC\server\share is a server.
        if re.search(r"\\[ .]*\.\.[ .]*(?:\\|$)", text):
            return True
        if re.match(r"[A-Za-z]:", text[4:]):
            return False
    return not any(PureWindowsPath(text).is_relative_to(PureWindowsPath(str(place))) for place in places())


# The last word in the name of an argument that holds a place on the disk (workspacePath, render_path, cwd), and other names
# that do. What a text, a question or a web address begins with says nothing: "// a comment" is no server.
_PLACE_WORDS = frozenset({"path", "file", "folder", "dir", "directory", "root", "home", "cwd", "repo", "workspace", "project", "place",
                          "worktree", "manifest"})
_PLACE_NAMES = READS | WRITES | MAYBE | frozenset({
    "from", "to", "a", "b", "recording", "events", "overlay", "sheet", "glb", "asset", "neighbours", "destination", "dest", "src", "edit",
    "screens", "run", "attachments", "design", "watermark", "music", "narrator", "references", "brief", "since", "build",
    "baseline", "config", "plan"})
# In a list of places ("references", "folders") every text is one, whatever its own name, except these.
_WORDS = frozenset({"text", "string", "content", "contents", "body", "title", "label", "note", "query", "prompt", "old", "new", "code", "url"})
_ON_A_SERVER = re.compile(r"[\s\"]*(?:[\\/]{2,}[^\s\\/]|[\\/]\?\?[\\/])")
_HANDED_ON = frozenset({"arguments", "args", "calls"})  # for another tool, which judges it by its own rule
_OWN_ARGS = ("gamedev.", "cua.", "roblox.", "attention.", "execution.", "experience.", "intelligence.", "options.", "quality.",
             "situation.", "taste.", "work.")  # these use them themselves
# These ask the person about the folder by its text (neyvia_gamedev.asking), so their question is left to them.
_ASKS = {"gamedev.unity_change": ("project", "source"), "gamedev.unity_status": ("project",), "gamedev.unity_judge": ("project",),
         "gamedev.asset_validate": ("path",), "gamedev.project_status": ("projectPath",), "gamedev.sessions": ("projectPath",),
         "mobile.setup": ("project",), "mods": ("project",), "mods.inspect": ("project",),
         "project.create": ("path",), "folder.create": ("path",), "notes.folder": ("folder",), "permissions.propose": ("folders",)}


def _last_word(field: str) -> str:
    return (re.sub(r"(?<=[a-z0-9])(?=[A-Z])|[_-]", " ", field).lower().split() or [""])[-1]


def _file_address(value: str) -> bool:
    """A browser leaves out what cannot be seen in an address before it reads it."""
    return bool(re.match(r"[\x00-\x20\"]*file:", re.sub(r"[\t\r\n]", "", value[:200]), re.I))


def _names_a_place(field: str, value: str) -> bool:
    last = _last_word(field)
    if last.removesuffix("s") == "url" and _file_address(value):
        return True  # a browser opens the file it names
    # A brief or a source can also be a text of several lines.
    return last in _PLACE_WORDS or last.removesuffix("s") in _PLACE_WORDS or field in _PLACE_NAMES and "\n" not in value.strip()


def _asks_itself(tool: str, args: dict[str, Any]) -> frozenset[str]:
    """The arguments of this call the tool itself asks the person about, judged by their text, before it looks at them."""
    from .neyvia_gamedev import asked_about
    return frozenset((*_ASKS.get(tool, ()), *asked_about(tool, args)))


def _place_text(value: str) -> str:
    """The path a text names: a file address read as a browser reads it, anything else as it is."""
    if not _file_address(value):
        return value.strip()
    from .native_access import _page_path
    return _page_path(value.strip().strip('"').strip())


def _named_places(args: Any, skip: Iterable[str], field: str = "", depth: int = 0, among: bool = False) -> Iterable[str]:
    """``among``: these texts stand in something whose name says that it holds places."""
    if isinstance(args, dict):
        among = among or _names_a_place(field, "")
        for key, value in args.items() if depth < 12 else ():
            if key in skip:
                continue
            if among and _ON_A_SERVER.match(str(key)):
                yield str(key).strip()
            if isinstance(value, str) and _last_word(field) in {"file", "files"} and re.search(r"[./\\]", str(key)):
                continue  # {"files": {path: content}}
            yield from _named_places(value, skip, str(key), depth + 1, among)
    elif isinstance(args, (list, tuple)):
        for value in args:
            yield from _named_places(value, skip, field, depth, among)
    elif isinstance(args, str) and (_names_a_place(field, args) or among and _last_word(field) not in _WORDS and "\n" not in args.strip()):
        text = _place_text(args)
        if _ON_A_SERVER.match(text):
            yield text


def own_places(root: Any, folders: Iterable[Any] = ()) -> Iterable[Any]:
    """Every folder a call here may name although it lies on another computer: the project of the call and of its chat, the
    person's own projects, notes and NAS shares, and what they allowed for this call. Looked up only for a path that is on
    another computer, the nearest first."""
    from .nas_transfer import named_nas_shares
    from .neyvia_files_tools import places
    from .neyvia_gamedev import allowed_folders
    from .ui_command_bus import bus_for
    for place in (*folders, root, CALLER_FOLDER.get(), chat_record(root).get("workspaceRoot"), REPO, *allowed_folders()):
        if place:
            yield place
    yield Path(root).resolve()
    yield from bus_for(root).get("projects", {})
    yield from (place["path"] for place in places(root))  # the same folders with a mapped drive or a link followed
    yield from named_nas_shares()


def elsewhere_refusal(root: Any, tool: str, args: Any, *, folders: Iterable[Any] = (), client: dict | None = None) -> str:
    """Why this call may not look at a path it names, or "". For every way in (a gateway, the tool registry, the service, a
    program's command), before anything reads the path: on Windows the first look already signs in to the server it names, and
    a tool that judges the path afterwards comes too late.

    The person's own window and a chat with Full access name what they like; ``workspace.*`` never leaves its project, so
    there it is said at once. ``client``: the chat that asks, where the call itself does not carry it.
    """
    if not isinstance(args, dict):
        return ""
    from .browser_site_policy import current_chat
    from .cua_policy import FULL_ACCESS, _chat_record
    from .local_caller import ASKED_BY_PERSON
    from .neyvia_workspace_tools import danger_mode
    from .ui_command_bus import bus_for
    tool, unasked = str(tool).removeprefix("neyvia."), None
    handed = frozenset() if tool.startswith(_OWN_ARGS) else _HANDED_ON
    for value in _named_places(args, handed):
        if not on_other_server(value, lambda: own_places(root, folders)):
            continue
        if unasked is None:
            if not tool.startswith("workspace."):
                mode = (_chat_record(root, client) if client else chat_record(root)).get("permissionMode")
                if (FULL_ACCESS_CALL.get() or mode in FULL_ACCESS or danger_mode(bus_for(root).root)
                        or ASKED_BY_PERSON.get() is True and not client and not current_chat()):
                    return ""
            unasked = frozenset(_named_places(args, handed | _asks_itself(tool, args)))
        if value in unasked:
            return (f"{value[:300]} is on another computer, in a folder that is not one of the projects in Neyvia, so nothing was looked at "
                    "there. Give a path in this project, or ask the person to add that folder as a project first.")
    return ""


def _relative(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) < 400 and "\n" not in value and not _FULL.match(value)


def _kind(tool: str, field: str, schema: dict[str, Any]) -> str:
    """'read', 'write', 'maybe' or '' for one field of one tool."""
    tool = tool if tool in ONLY or tool.startswith(ELSEWHERE) else "neyvia." + tool.removeprefix("neyvia.")  # CL drops the prefix
    if tool in ONLY and field in ONLY[tool]:
        return ONLY[tool][field]
    if tool.startswith(ELSEWHERE) or _INSIDE.search(str(schema.get("description") or "")):
        return ""
    return "read" if field in READS else "write" if field in WRITES else "maybe" if field in MAYBE else ""


def full_paths(tool: str, schema: dict[str, Any], args: dict[str, Any], folder: Any = None, own: Any = None) -> tuple[dict[str, Any], list[str]]:
    """(arguments with relative paths made full, what each was read as). `own` is the folder Neyvia's service works in."""
    folder = str(folder or CALLER_FOLDER.get() or "")
    props = schema.get("properties") or {}
    if not folder or not isinstance(args, dict):
        return args, []
    anchored = [key for key in ANCHORS if args.get(key) and key in props] if "neyvia." + tool.removeprefix("neyvia.") not in NOT_ANCHORED else []
    result, notes = dict(args), []
    for field, value in args.items():
        kind = _kind(tool, field, props[field]) if isinstance(props.get(field), dict) else ""
        if not kind or anchored and field not in anchored:
            continue
        new = [_full(row, kind, folder, own) for row in value] if isinstance(value, list) else _full(value, kind, folder, own)
        if new != value:
            result[field] = new
            notes.append(f"{field} as " + (", ".join(map(str, new[:3])) if isinstance(new, list) else new))
    return result, notes


def _full(value: Any, kind: str, folder: str, own: Any) -> Any:
    if not _relative(value):
        return value
    here = os.path.normpath(os.path.join(folder, value))
    if not os.path.exists(here):
        if kind == "maybe" or "*" in value:
            return value
        for other in ((own, REPO) if kind == "read" else ()):
            there = os.path.normpath(os.path.join(str(other), value)) if other else ""
            if there and os.path.exists(there):
                return there.replace("\\", "/")
    return here.replace("\\", "/")
