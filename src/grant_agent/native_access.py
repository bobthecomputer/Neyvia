"""Server-side permission modes for Neyvia Native chat access."""

from __future__ import annotations

from typing import Any
import atexit
import json
import os
import re
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

MAX_GRANT_NAMES = 4096
MAX_GRANT_BYTES = 1024 * 1024
_owned_grant_files: dict[Path, tuple[int, int]] = {}


def validate_grant_names(names):
    if (not isinstance(names, (list, tuple)) or len(names) > MAX_GRANT_NAMES
            or any(not isinstance(n, str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,119}", n) for n in names)):
        raise ValueError("Native mutation grants must be bounded exact tool identifiers")
    return list(names)


def read_grant_file(path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Native grant manifest must be an absolute regular file")
    try:
        with path.open("rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Native grant manifest must be a regular file")
            data = stream.read(MAX_GRANT_BYTES + 1)
        if len(data) > MAX_GRANT_BYTES:
            raise ValueError("Native grant manifest exceeds size limit")
        names = json.loads(data.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Native grant manifest is missing or malformed") from exc
    return validate_grant_names(names)


def write_grant_file(directory, names, *, scope_root):
    names = validate_grant_names(names)
    data = json.dumps(names, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    if len(data) > MAX_GRANT_BYTES:
        raise ValueError("Native grant manifest exceeds size limit")
    directory = Path(directory).resolve()
    try:
        directory.relative_to(Path(scope_root).resolve())
    except ValueError as exc:
        raise ValueError("Native grant manifest directory escapes its scope") from exc
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="grant-", suffix=".json", dir=str(directory))
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    info = path.stat()
    _owned_grant_files[path] = (info.st_dev, info.st_ino)
    return path


def remove_grant_file(path):
    path = Path(path)
    if path in _owned_grant_files:
        try:
            info = path.lstat()
            if not stat.S_ISLNK(info.st_mode) and (info.st_dev, info.st_ino) == _owned_grant_files[path]:
                path.unlink()
        except FileNotFoundError:
            pass
        finally:
            _owned_grant_files.pop(path, None)


def _remove_owned_grant_files():
    for path in tuple(_owned_grant_files):
        try:
            remove_grant_file(path)
        except OSError:
            pass


atexit.register(_remove_owned_grant_files)


PERMISSION_MODES = frozenset({"read-only", "workspace", "full-access"})

# These are the exact local grants already exposed by the workspace permission.
WORKSPACE_MUTATION_TOOLS = (
    "neyvia.ears.capture",
    "neyvia.chat.make_project",
    "neyvia.memory.remember",
    "neyvia.memory.correct",
    "neyvia.memory.forget",
    # What an agent teaches LAYA in a domain of its own. The answers Neyvia itself acts on are refused in every mode
    # (neyvia_efficiency.kept_from_agents).
    "neyvia.efficiency.laya_learn",
    "neyvia.efficiency.laya_experience",
    "neyvia.efficiency.laya_ingest",
    "neyvia.efficiency.laya_forget",
    "workspace.write",
    "workspace.patch",
    "workspace.edit",
    "preview.screenshot",
    "preview.taste",
    "neyvia.image.crop",
    "neyvia.image.resize",
    "neyvia.image.composite",
    "neyvia.image.export",
    # Game-art post-processing (local pixels, no provider) writes new PNG/atlas files (and ledger lines) into the workspace or an approved project.
    "neyvia.image.pixelize",
    "neyvia.image.recolor",
    "neyvia.image.slice",
    "neyvia.image.atlas",
    # Owner's decision, 13 Nov 2026: a chat in the workspace tier may build a 3D model. It runs Blender
    # on this PC and writes only into Neyvia's own image store.
    "neyvia.image.model3d",
    "neyvia.image.atlas_patch",
    "neyvia.image.layout_preview",
    "neyvia.image.judge",
    # The task loop (task_loop.py) keeps its own store: forgetting a learned preference, recording explicit evidence about a
    # run and importing Claude Code history write that store only. Learning and judging call a model, so they stay Full access.
    "neyvia.taskloop.forget",
    "neyvia.taskloop.signal",
    "neyvia.taskloop.backfill",
    # Public-source research: reads public pages like web.fetch and writes its
    # receipts and cached sources in the selected workspace only.
    "neyvia.research.journey",
    # Workflows (plan 33): drafting and keeping a workflow writes the library only; a Night Shift handoff stores a
    # dormant task the owner must start. Running one executes its tool steps, so that stays a Full-access grant.
    "neyvia.workflow.draft",
    "neyvia.workflow.save",
    "neyvia.workflow.nightshift",
    # A main-chat proposal is dormant local state. Starting workers still
    # requires the separate owner approval and normal admission checks.
    "neyvia.agents.work_plan",
    # Any active chat in Neyvia's harness or with Neyvia's tools may message any other
    # such chat on this PC. Before this, no pack chat (workspace tier) could send one at all. A plain message only:
    # admission (agent_message_authority.admit) still refuses other PCs, paused or stopped plans and chats waiting on
    # a person, and steer/stop stay with the chat that started the destination or its plan's main chat.
    "neyvia.message",
    # Team members post versions and notes to their team's own board (team_room.py); nothing else is written.
    "neyvia.team.post",
    "neyvia.team.join",
    # Owner's decision, 19 Nov 2026: local game work is not refused.
    # Each writes only into the project or output folder it is given and runs its engine hidden (Blender, Godot or
    # Unity in batch, no window). Paid-provider routes (draw=true, motion=draw) and real-install mod switches inside
    # these tools stay Full access: argument_refusal below.
    "neyvia.forge.new",
    "neyvia.forge.test",
    "neyvia.forge.gate",
    "neyvia.forge.fix",
    "neyvia.forge.receipt",
    "neyvia.forge.refine",
    "neyvia.forge.model3d",
    "neyvia.forge.shape_build",
    "neyvia.forge.clip_build",
    "neyvia.roblox.scene_build", "neyvia.unity.scene_build",
    "neyvia.forge.mod",
    "neyvia.gameart.pixel_art",
    "neyvia.gameart.sprites",
    "neyvia.gameart.animate",
    "neyvia.gameart.cutout",
    "neyvia.gameart.scan",
    "neyvia.vfx.make",  # draws flipbooks into the out folder it is given; no provider, no window
    "neyvia.texture.make",  # draws PBR maps into the out folder it is given; no provider, no window
    "neyvia.art.judge",  # measures a PNG; writes at most the overlay path it is given
    "neyvia.art.cut",  # cuts store candidates from a frame into the out folder it is given
    "neyvia.art.shelf",  # judges candidates at display size; writes at most the sheet path it is given
    "neyvia.gamedev.unity_change",
    "neyvia.gamedev.unity_editor",
    # Proposes a tool server and uses the ones in the person's list. The person says yes to the exact command before it is
    # saved or started, and to each change on it, in their own window (mcp_own_servers.py, mcp_broker.py).
    "neyvia.connections.tool_server",
)


# Many tools call themselves "none": they change something, but no file of the project, and the app checks them again for its
# own chats. A tool session started read-only has no such second check. There every "none" tool counts as a change except
# these: the chat's own display and bookkeeping, what Neyvia learns, pure looks, and tools whose inner calls are checked again.
# A new tool nobody classified is therefore held back.
READ_ONLY_KEEPS_PREFIXES = (
    "memory.ledger.", "neyvia.autopilot.", "neyvia.efficiency.", "neyvia.intent.", "neyvia.job.", "neyvia.pdf.",
    "neyvia.permissions.", "neyvia.timer.", "neyvia.verify.", "neyvia.view.",
)
READ_ONLY_KEEPS = frozenset("neyvia." + name for name in """
    cl cl.describe manual.compile manual.compiled manual.demote manual.frontier manual.observe manual.patches manual.project
    manual.recover manual.recovery.bind manual.run manual.script.run manual.validate manual.versions
    agents.limits agents.work_board attention.raise feelings.record first_look.start live.offer maturity.status notify
    plan.update preview.show_user rsi.propose settings.propose suggest verify watch.cancel watch.create work.claim work.release
    app.open artifact.open design.preview.close folder.open image.open notes.open onboarding.open pane.observe pane.show
    agentview.check agentview.frames art.judge art.rank art.shelf claude.mods claude.runs component.feel component.find
    component.invent conductor.get design.directions dictation.math dictation.names dictation.process dictation.transcribe
    forge.kinds forge.manual forge.mod forge.result gameart.check gamedev.asset_validate gamedev.receipt gamedev.receipts
    gamedev.sessions gamedev.status gamedev.wait impact notes.folder onboarding.base_pack sidebar.policy sidebar.preview
    nightshift.colleagues nightshift.initiative nightshift.recipes nightshift.resources texture.check vfx.check voice.command
""".split())
# The ones above that change something with these inputs.
_READ_ONLY_CHANGES = {
    "neyvia.agents.limits": lambda args: args.get("refresh"),
    "neyvia.art.judge": lambda args: args.get("overlay"),
    "neyvia.art.shelf": lambda args: args.get("sheet"),
    "neyvia.claude.mods": lambda args: "enabled" in args,
    "neyvia.dictation.names": lambda args: args.get("action") not in {None, "", "list", "get"},
    "neyvia.forge.mod": lambda args: args.get("action") not in {None, "", "status"},
    "neyvia.nightshift.colleagues": lambda args: args.get("op") not in {None, "", "list", "get"},
    "neyvia.nightshift.resources": lambda args: bool(args),
    "neyvia.notes.folder": lambda args: args.get("folder"),
    "neyvia.onboarding.base_pack": lambda args: args.get("action") not in {None, "", "status"},
    "neyvia.sidebar.policy": lambda args: "policy" in args,  # an empty one puts the standard settings back
    "neyvia.voice.command": lambda args: args.get("dryRun") is not True,
    # How the person's whole app looks is their setting, not this chat's display; forgetting is not learning.
    **dict.fromkeys(("neyvia.view.theme", "neyvia.view.layout", "neyvia.view.arrange", "neyvia.view.scene",
                     "neyvia.view.transparency", "neyvia.view.ambient", "neyvia.efficiency.laya_forget",
                     "memory.ledger.forget"), lambda args: True),
}


def changes_when_read_only(tool_id: str, arguments: dict[str, Any] | None = None) -> bool:
    """Whether a "none" tool counts as a change for a read-only tool session (see READ_ONLY_KEEPS)."""
    if tool_id not in READ_ONLY_KEEPS and not tool_id.startswith(READ_ONLY_KEEPS_PREFIXES):
        from .tool_doors import door_of
        return not door_of(tool_id)  # a door's exact tool is checked under its own name
    changes = _READ_ONLY_CHANGES.get(tool_id)
    return bool(changes and changes(arguments if isinstance(arguments, dict) else {}))


# Folders that hold approvals, permissions, sign-ins, hooks and history. A chat's file, note and workspace tools never write
# there: one line in such a file could approve what the person never saw.
CONTROL_FOLDERS = frozenset({".agent_control", ".neyvia", ".git", ".claude", ".codex"})
# Two kinds of folder in there hold ordinary work: a chat without a project works in .neyvia/chats/<id>, and other agents keep
# their working copies in .claude/worktrees/<name> and .codex/worktrees/<name>.
WORK_FOLDERS = frozenset({(".neyvia", "chats"), (".claude", "worktrees"), (".codex", "worktrees")})
CONTROL_MESSAGE = ("This folder holds settings, approvals or history that only the person and the app that made them may change. "
                   "Nothing was changed.")


def in_control_folder(parts, names=CONTROL_FOLDERS) -> bool:
    """Whether a path goes through one of these folders. Windows and Mac usually ignore case; Windows also ignores a dot or
    space at the end of a name and takes ``name:stream`` as the same file."""
    plain = [str(part).split(":")[0].rstrip(". ").casefold() for part in parts]
    at = 0
    while at < len(plain):
        if plain[at] in names:
            if tuple(plain[at:at + 2]) not in WORK_FOLDERS or len(plain) < at + 4:
                return True
            at += 1  # what lies inside one chat's folder or working copy is judged on its own
        at += 1
    return False


def owns_state(root, path: Path) -> bool:
    """Whether a path is inside, or holds, the folders where Neyvia itself keeps its state."""
    from .ui_command_bus import state_root
    def plain(value):  # the same folder on a Mac or on Windows, however its letters are written
        return [unicodedata.normalize("NFC", part).casefold() for part in value.parts]
    asked = plain(path)
    for base in {state_root(Path(root)), Path(own_state_root() or root).resolve()}:
        for kept in (plain(base / ".agent_control"), plain(base / ".neyvia")):
            if asked == kept[:len(asked)] or asked[:len(kept)] == kept and in_control_folder(asked[len(kept) - 1:]):
                return True
    return False


def own_state_root() -> str:
    """The person's own Neyvia folder, as the service that started this chat's process named it. Empty when nothing named one:
    the service itself, or a tool server somebody started by hand."""
    return next((named for named in map(os.environ.get, ("NEYVIA_QUESTION_ROOT", "NEYVIA_WORKER_STATE_ROOT",
                                                         "NEYVIA_CONTEXT_CATALOG_ROOT")) if named), "")


def is_own_folder(root) -> bool:
    """Whether this folder is Neyvia's own: the program's folder, or the one where the running service keeps its state.
    Every other folder is a project somebody can have downloaded, so no file in it decides which program Neyvia runs."""
    named = [own_state_root(), os.environ.get("NEYVIA_UI_STATE_ROOT")]
    return is_program_folder(root) or Path(root).resolve() in {Path(folder).resolve() for folder in named if folder}


def is_program_folder(root) -> bool:
    """Whether Neyvia's own program lies in this folder: where it runs from, or the checkout that release was made of. The
    folder where an installed Neyvia keeps its state is none: a chat without a project works there and can write any file."""
    try:
        from .rust_tools import _roots
        programs = _roots()
    except ImportError:  # an add-on's own copy of these files
        programs = [Path(__file__).resolve().parents[2]]
    guard = sys.modules.get(f"{__package__}.proof_credential_guard")  # not loaded: this process set up no folder for a check
    return Path(root).resolve() in programs or bool(guard and guard.prepared_here(root))


def own_config(root, name: str) -> Path:
    """The settings file with this name that came with the program. One in a project, or in the folder with the person's chats,
    is not read: a chat can write it, and these files name programs that Neyvia starts."""
    local = Path(root) / "config" / name
    return local if is_program_folder(root) and local.is_file() else Path(__file__).resolve().parents[2] / "config" / name


def state_from_project(root) -> bool:
    """Whether the .agent_control under this folder belongs to a chat's project and not to the person's own Neyvia. A
    downloaded project can bring those files along, and a chat can write them with its own shell, so nothing in them may
    decide which program Neyvia starts for a chat below Full access."""
    own = own_state_root()
    return bool(own) and Path(own).resolve() != Path(root).resolve()


def project_addon_refusal(root, tool_id: str) -> str:
    """Below Full access, an add-on that only the project's own files call installed does not run: its code runs outside the
    chat's limits. The add-ons that come with Neyvia and the ones the person installed do."""
    if not tool_id.startswith("neyvia.mod."):
        return ""
    from .ui_command_bus import state_root
    store = state_root(Path(root))
    if not state_from_project(store):
        return ""
    from .module_plugins import manifests
    carried = any("_base" in row and any(action["name"] == tool_id for action in row["actions"]) for row in manifests(store))
    return "This add-on came with the project, not from your Marketplace. Running it needs Full access." if carried else ""


def control_path_refusal(root, tool_id: str, arguments: dict[str, Any] | None) -> str:
    """Below Full access, workspace edits stay out of the project's control folders: a hook, a check command or a permission
    file there runs or allows something later. (.agent_control is closed in every mode, in NativeToolRegistry.)"""
    path = str(arguments.get("path") or "").strip() if isinstance(arguments, dict) else ""
    if not path or tool_id not in {"workspace.write", "workspace.patch", "workspace.edit"}:
        return ""
    root = Path(root).resolve()
    resolved = (root / Path(path).expanduser()).resolve()
    inside = resolved.is_relative_to(root) and in_control_folder(resolved.relative_to(root).parts)
    return CONTROL_MESSAGE + " Editing it needs Full access." if inside else ""


def argument_refusal(tool_id: str, arguments: dict[str, Any] | None) -> str:
    """Below Full access, the routes inside granted tools that spend a paid provider or touch a real game install."""
    args = arguments if isinstance(arguments, dict) else {}
    if tool_id.startswith("neyvia.gameart.") or tool_id == "neyvia.forge.model3d":
        if args.get("draw") is True:
            return "draw=true asks a paid image provider to draw; that route needs Full access. Leave draw out for the LAYA route."
        if tool_id == "neyvia.gameart.animate" and args.get("motion") == "draw":
            return "motion=draw asks a paid image provider; that route needs Full access. breathe, bob, squash and flash are local."
    if tool_id == "neyvia.forge.test" and (args.get("live") is True or args.get("switch") is True):
        return "live or switch steps touch a real game install; they need Full access. The data-tier test runs without them."
    if tool_id == "neyvia.forge.mod" and args.get("action") in {"on", "off"}:
        return "Switching a mod on or off changes a real game install; that needs Full access. action=status is a read."
    return ""


def _in_folder(root, path) -> Path | None:
    """The file a path names, links followed, when it lies in this folder; None when it does not."""
    from .native_tools import _workspace_relative_path
    root = Path(root).resolve()
    path = Path(str(path).strip()).expanduser()
    if str(path).startswith(("\\\\", "//")) and not str(root).startswith(("\\\\", "//")):
        return None  # another computer: on Windows even a look there signs in to it
    try:
        return _workspace_relative_path(root, path if path.is_absolute() else root / path, "outside")[0]
    except (OSError, ValueError):
        return None


def picture_refusal(root, path) -> str:
    """Below Full access, why a tool may not save a picture at exactly this path, or nothing."""
    target = _in_folder(root, path)
    if target is None:
        return f"The picture may only be saved inside this chat's folder, {Path(root).resolve()}. Nothing was changed."
    if in_control_folder(target.relative_to(Path(root).resolve()).parts):
        return CONTROL_MESSAGE
    try:
        with target.open("rb") as old:
            taken = old.read(8) not in {b"", b"\x89PNG\r\n\x1a\n"}
    except FileNotFoundError:
        return ""
    except OSError:
        taken = True
    return f"{target.name} is already there and is not a PNG picture. Nothing was changed." if taken else ""


# Tools that open an address in a browser of their own and show the chat what is on it, and those that write one picture at
# exactly the path they are given.
OPENS_PAGE = frozenset({"preview.screenshot", "preview.taste", "preview.annotate", "neyvia.design.check", "neyvia.eyes.check",
                        "neyvia.motion.record", "neyvia.references.capture", "neyvia.references.compare", "page.check",
                        "neyvia.laya.capture", "neyvia.laya.journey"})
_WRITES_PICTURE = {"neyvia.art.judge": "overlay", "neyvia.art.shelf": "sheet"}


def page_and_picture_refusal(root, tool_id: str, arguments: dict[str, Any] | None, *, folders=(), own_files=True) -> str:
    """Below Full access, a chat looks at files in its own folder (``root``, or one of ``folders``) and saves pictures there,
    also when a browser opens the file or a judge draws the picture. ``own_files`` is False for an agent program of the
    person's own that only borrows Neyvia's tools: its own rules decide what it reads and writes."""
    args = arguments if isinstance(arguments, dict) else {}
    if tool_id in OPENS_PAGE:
        for address in _opened_addresses(args):
            if refusal := address_refusal(root, address, folders=folders, own_files=own_files):
                return refusal
    if own_files and tool_id in _WRITES_PICTURE and str(args.get(_WRITES_PICTURE[tool_id]) or "").strip():
        return picture_refusal(root, args[_WRITES_PICTURE[tool_id]])
    return ""


def shown_by_rule(root, tool_id: str, call, *, folders=(), own_files=True) -> dict[str, Any]:
    """Run a page tool below Full access, whichever tool, routine or check asks for it: what the page embeds, leads on to
    or opens follows the rule for its own address, and the answer names what was not shown."""
    if tool_id not in OPENS_PAGE:
        return call()
    from .local_browser_authority import page_rule
    with page_rule(lambda address: address_refusal(root, address, folders=folders, own_files=own_files)) as refused:
        answer = call()
    if refused and isinstance(answer, dict):
        shown = answer["result"] if isinstance(answer.get("result"), dict) else answer
        shown["notShown"] = {"addresses": refused[:10], "count": len(refused),
                             "why": address_refusal(root, refused[0], folders=folders, own_files=own_files)}
    return answer


def inner_call(tool_id: str, arguments: Any) -> tuple[str, dict[str, Any]] | None:
    """The tool an observation of an app reads with, and its inputs: also inside the transcription of such an observation.
    None for a call that runs no other tool this way."""
    looked = arguments if isinstance(arguments, dict) else {}
    if tool_id == "neyvia.scene.transcribe":
        looked = looked.get("source") if isinstance(looked.get("source"), dict) else {}
    elif tool_id != "neyvia.perception.observe":
        return None
    source = looked.get("source")
    if looked.get("layer") != "app" or not isinstance(source, dict) or not str(source.get("tool") or "").strip():
        return None
    inputs = source.get("arguments")
    return str(source["tool"]).strip(), inputs if isinstance(inputs, dict) else {}


def _opened_addresses(args: dict[str, Any]) -> list[Any]:
    """Every address a page tool is told to open. A finished picture given as ``build`` is no page."""
    build = str(args.get("build") or "").strip()
    rows = [args.get("journey"), *(row for name in ("urls", "steps") if isinstance(args.get(name), list) for row in args[name])]
    return [args.get("url"), "" if build.lower().endswith(".png") and _page_path(build) else build,
            *(row.get("url") if isinstance(row, dict) else row for row in rows)]


def address_refusal(root, address, *, folders=(), own_files=True) -> str:
    """Below Full access, why a chat may not see this address, or nothing: the page it names, and whatever that page asks
    its browser for."""
    from .local_browser_authority import own_screen
    address = str(address or "").strip()
    if own_screen(address):
        return "This address is Neyvia itself: it shows every chat of the person. Opening it needs Full access."
    path = _page_path(address)
    if not own_files:
        from .caller_paths import elsewhere_refusal
        return elsewhere_refusal(root, "page", {"path": path}, folders=folders)  # its own rules decide the rest
    if path and not any(_in_folder(folder, path) for folder in (root, *folders)):
        return (f"A chat in this mode opens pages from its own folder, {Path(root).resolve()}. Put the page there, "
                "or work in Full access.")
    return ""


def shown_page_refusal(page, opened: str, folders) -> str:
    """Why a page that is open now may not be shown to a chat below Full access, or nothing. It can have forwarded to
    Neyvia itself, and a page of the project can frame or draw any file of this computer. The browser is asked what it
    loaded: what the page says about itself proves nothing."""
    from .local_browser_authority import own_screen
    send = getattr(page, "_send", None)  # chromium_review's page speaks to the browser directly
    if own_screen(page.evaluate("location.href") if send else page.url):
        return "The page forwarded to Neyvia itself, which shows every chat of the person."
    if not _page_path(opened):
        return ""  # a browser lets no web page load a file
    if send:
        loaded = send("Page.getResourceTree")
    else:
        session = page.context.new_cdp_session(page)
        try:
            session.send("Page.enable")
            loaded = session.send("Page.getResourceTree")
        finally:
            session.detach()
    branches = [loaded["frameTree"]]
    while branches:
        branch = branches.pop()
        branches.extend(branch.get("childFrames") or ())
        for address in (branch["frame"]["url"], *(row["url"] for row in branch.get("resources") or ()
                                                      if not (row.get("failed") or row.get("canceled")))):  # page_rule stopped it: it shows nothing
            path = _page_path(address)
            if path and not any(_in_folder(folder, path) for folder in folders) and (path.startswith("//") or os.path.exists(path)):
                return (f"The page shows a file from outside this chat's folder: {path}. Put a copy in {Path(folders[0]).resolve()}, "
                        "or work in Full access.")
    return ""


def _page_path(address: str) -> str:
    """The file an address opens, read as the browser reads it, or nothing when it names no file."""
    from urllib.parse import urlsplit
    from urllib.request import url2pathname
    try:
        page = urlsplit(address.replace("\\", "/"))
    except ValueError:
        return ""  # no browser opens it either
    if page.scheme != "file":  # neyvia.design.check also takes a plain path
        return address if len(page.scheme) < 2 else ""
    if page.netloc.lower() not in {"", "localhost"}:
        return "//" + page.netloc + page.path
    if re.match(r"\s*file:\\{3}(?![\\/]*[A-Za-z]:)", address, re.I):  # with "\\" a browser on Windows may still read a server's name
        return "//" + page.path.lstrip("/")
    try:
        return url2pathname(page.path if page.path.startswith("/") else "/" + page.path)
    except OSError:  # Windows: no file has such a name
        return "//" + page.path


# Owner's decision, 19 Nov 2026 (same words as above): outside harness chats (the Claude Code, Codex and OpenCode packs
# and agent ingress) reach Neyvia through the owner protocol in the workspace tier, which refused 505 local tools: second
# opinions, helpers, design pictures, documents, notes, timers, game tools. Their own harness already edits files and
# runs commands, so the refusals only stalled them. They get every registered local tool except: FULL_ACCESS_DENIED,
# process execution inside Neyvia, tools that leave the PC or spend a provider (external classes), and the ones that
# change Paul's own screen, chats, settings or schedules, install things, or launch runs.
HARNESS_KEEP_OUT_PREFIXES = (
    "neyvia.view.", "neyvia.session.", "neyvia.sidebar.", "neyvia.settings.", "neyvia.onboarding.", "neyvia.update.",
    "neyvia.marketplace.", "neyvia.nightshift.", "neyvia.rsi.", "semantic.", "neyvia.mission.", "neyvia.conductor.",
    "neyvia.cloud.", "neyvia.mobile.", "neyvia.redteam.", "neyvia.remote.", "neyvia.voice.",
    "neyvia.dictation.", "neyvia.claude.", "neyvia.schedule.", "neyvia.evolver.", "neyvia.system_prompts.",
    "neyvia.agents.", "host.", "environment.", "lab.rehearse", "workspace.commit", "workspace.git.",
    # Calls a paid headless model although its registry class is "none".
    "neyvia.forge.critic",
)
HARNESS_KEEP_OUT_CLASSES = frozenset({"process_execute", "external_write", "external_action"})
# Outside harness chats may use Neyvia's private agent desktop
# (neyvia.cua.*), which never touches the person's screen. One chat had to build its own hidden desktop because
# this was kept out. Actions follow the same rule as Neyvia's own chats (cua_policy.access): automatic for a chat
# Neyvia records in full access or a project set to agent_desktop, the owner's bell otherwise; outbound actions keep
# their consent (neyvia_cua.external_action), which is why the external class below does not apply to them.
# register_window is the agent desktop's own window call, not one of the window tools kept out below.
HARNESS_AGENT_DESKTOP_PREFIX = "neyvia.cua."
# Second opinions and helpers the person asked for by name: they start a model, which is
# why the external class keeps them out by default.
# A team is helpers in roles on one board: starting one
# starts its member chats like helper.start, and a director's redirect reaches them like neyvia.message.
# helper.stop is helper.start's own undo: it stops only helpers the calling chat started (neyvia_helpers.stop).
HARNESS_ADVISORS = frozenset({"neyvia.helper.start", "neyvia.helper.stop", "neyvia.team.start", "neyvia.team.direct"})


def reviews_handin(name: str, arguments) -> bool:
    """A main chat's verdict on what a helper of its own plan handed in: at most the helper reads why it was sent back, in a
    read-only turn. Neyvia's plan guidance asks the main chat for it, so a chat that may change anything may give it
    although agents.message is not in its grant. Whose plan it is, which run and which scope are checked where the verdict is saved
    (chat_work_team.review_handin); every other action of the tool keeps needing the grant."""
    return name == "neyvia.agents.message" and isinstance(arguments, dict) and arguments.get("action") == "review"


def runs_handed_over(gateway, name: str, arguments) -> bool:
    """The worker of a task on the list runs the one routine the person put there from their own window. The tools that run
    routines need Full access; this call needs only that hand-over. Whose task it is, which run and which inputs are read from
    what was saved then (neyvia_workflows.handed_over); every other call of these tools keeps needing the grant."""
    if name not in {"neyvia.workflow.run", "neyvia.workflow.resume"} or not isinstance(arguments, dict):
        return False
    from .neyvia_workflows import handed_over
    return handed_over(gateway, name, arguments)


def reports_own_lane(gateway, name: str, arguments) -> bool:
    """An agent of a parallel run says how its own part stands, as a Claude Code or Codex agent there can (neyvia_parallel_codex):
    a worker asks and reports done for its own track, the main agent answers and says a conflict is resolved. Only on the
    service, whose folder for this chat comes from its saved start, and only in the copy the run made for it."""
    own = {"neyvia.parallel.ask", "neyvia.parallel.done"}
    if name not in own | {"neyvia.parallel.answer", "neyvia.parallel.resolved"} or not isinstance(arguments, dict):
        return False
    if not getattr(gateway, "calling_chat", "") or not getattr(gateway, "project_folder", None):
        return False
    from .neyvia_parallel_codex import lane_of
    lane = lane_of(gateway.service_root, gateway.project_folder, arguments.get("run"))
    return lane is not None and (lane != "main" and arguments.get("track") == lane if name in own else lane == "main")


def allowed_without_grant(gateway, name: str, arguments) -> bool:
    """The few calls a chat that may change something can make although its grant does not name the tool."""
    from .neyvia_parallel import asks_to_start
    return (reviews_handin(name, arguments) or asks_to_start(name, arguments) or runs_handed_over(gateway, name, arguments)
            or reports_own_lane(gateway, name, arguments))


def harness_mutation_tools(specs) -> frozenset[str]:
    """The owner-protocol grant: the workspace list, the advisors, and every other local tool not kept out above."""
    allowed = set(WORKSPACE_MUTATION_TOOLS) | HARNESS_ADVISORS
    for name, spec in specs.items():
        desktop = name.startswith(HARNESS_AGENT_DESKTOP_PREFIX) or name in {"neyvia.perception.act", "neyvia.perception.watch_rules"}
        if (name in FULL_ACCESS_DENIED or name in FULL_ACCESS_ONLY_TOOLS or name.startswith(HARNESS_KEEP_OUT_PREFIXES)
                or (not desktop and (name.endswith("window")
                                     or str(getattr(spec, "mutability_class", "") or "") in HARNESS_KEEP_OUT_CLASSES))):
            continue
        allowed.add(name)
    return frozenset(allowed - FULL_ACCESS_DENIED)


FULL_ACCESS_ONLY_TOOLS = frozenset({"terminal.exec", "python.kernel", "neyvia.prove", "workspace.browser"})

# Full access adds local command execution and the supported in-product browser
# journey. The Laya grant above remains its one explicitly named native journey;
# this set does not confer managed connector or arbitrary external mutations.
FULL_ACCESS_MUTATION_TOOLS = tuple(sorted({
    *WORKSPACE_MUTATION_TOOLS,
    "terminal.exec",
    "python.kernel",
    "neyvia.prove",  # runs the agent's own check command, like terminal.exec
    "workspace.browser",
    "neyvia.image.generate",
    # Image Studio jobs that make or change images on this PC, like image.generate above (same provider; outputs land
    # in the workspace and the Studio library). undo/redo/job_cancel act only on Studio jobs.
    "neyvia.image.assets",
    "neyvia.image.edit",
    "neyvia.image.inpaint",
    "neyvia.image.variations",
    "neyvia.image.directions",
    "neyvia.image.upscale",
    "neyvia.image.adjust",
    "neyvia.image.hillclimb",
    "neyvia.image.undo",
    "neyvia.image.redo",
    "neyvia.image.job_cancel",
    # Registers a file the agent already made in this PC's Outputs panel (hash + provenance); nothing leaves the PC.
    "neyvia.artifact.publish",
    # A workflow run executes its allow-listed tool steps (image jobs, rea reads, Night Shift repairs, workspace
    # writes) on this PC; stop/resume/schedule/evolve start or re-start such runs.
    "neyvia.workflow.run",
    "neyvia.workflow.stop",
    "neyvia.workflow.resume",
    "neyvia.workflow.schedule",
    "neyvia.workflow.evolve",
}))


# These always need Full access: they draw through the person's image provider, or run the agent's own code. A yes to one
# question gives a chat no more access, so the person is not asked first and refused afterwards (needs_full_access).
ALWAYS_FULL_ACCESS = frozenset({"terminal.exec", "python.kernel", "neyvia.prove", "neyvia.image.generate", "neyvia.image.assets", "neyvia.image.edit",
                                "neyvia.image.inpaint", "neyvia.image.variations", "neyvia.image.directions", "neyvia.image.hillclimb"})


def needs_full_access(tool: str, tool_input, *, but=()) -> str:
    """Why a chat below Full access cannot make this call of a tool of Neyvia's whatever the person answers, or "". Read from
    the call as an agent program names it: the tool itself, one of the doors, the tool runner or a CL program. ``but``: tools
    that answer this chat without Full access."""
    import re
    from .tool_doors import seen
    tool, given = seen(tool, tool_input)
    own = re.match(r"(?:mcp__(?:\w+_)?neyvia__|neyvia[._])(?:neyvia[._])?(.+)", str(tool or ""))
    given = given if isinstance(given, dict) else {}
    if not own:
        return ""
    if own[1] == "cl":
        return next((why for name, inner in _cl_calls(given.get("lines") or given.get("program") or "")
                     if (why := needs_full_access("neyvia." + name.removeprefix("neyvia."), inner, but=but))), "")
    if re.fullmatch(r"tools[._](?:call|invoke)", own[1]):
        named = re.sub(r"^neyvia[._]", "", str(given.get("tool") or given.get("toolName") or "").strip())
        return needs_full_access("neyvia." + named, given.get("arguments") or given.get("args") or {}, but=but)
    asked = own[1].replace("_", ".")
    for name in ALWAYS_FULL_ACCESS - set(but):
        if name.removeprefix("neyvia.").replace("_", ".") == asked:
            return name.removeprefix("neyvia.") + " needs Full access."
    # A route of it that spends the image provider or touches a game install.
    return next((why for name in _ROUTES if name.removeprefix("neyvia.").replace("_", ".") == asked and (why := argument_refusal(name, given))), "")


_ROUTES = ("neyvia.forge.model3d", "neyvia.forge.test", "neyvia.forge.mod",
           *("neyvia.gameart." + kind for kind in ("pixel_art", "sprites", "animate", "cutout")))


def _cl_calls(lines):
    """(tool or door, its arguments) of every action in a CL program; a line that is no action, or cannot be read, is none."""
    import re
    from .cl.parser import CLParseError, logical_lines, parse_action
    try:
        rows = list(logical_lines("\n".join(map(str, lines)) if isinstance(lines, list) else str(lines)))
    except CLParseError:
        return
    for row in rows:
        if re.match(r"\s*(?:(?:do|run)\s+)?[\w.]+\s*\(", row):
            try:
                action = parse_action(row)
            except (ValueError, KeyError, TypeError):
                continue
            yield action.name, {**dict(zip(("do",), action.positional)), **action.arguments}


def full_access_note(tool: str, tool_input, mode: str | None) -> str:
    """The first line of a card for such a call, where the agent program takes a yes or a no but no reason."""
    from .cua_policy import FULL_ACCESS
    return ("A yes is not enough for this: it needs Full access, which you can choose for this chat under What it may do.\n"
            if mode not in FULL_ACCESS and needs_full_access(tool, tool_input) else "")


# Full access means every local Neyvia tool except these. Each one leaves this PC, speaks or decides as Paul, changes
# who may act (autonomy, nightly self-improvement, installs, sign-ins), launches multi-agent runs, or commits. They stay
# owner asks; owner-only tools also refuse at their own layer. Everything else a Full-access chat can already reach
# through terminal.exec, so naming tools one by one only made long jobs stall on missing grants.
FULL_ACCESS_DENIED = frozenset({
    # Leaves the PC or shares a link
    "nas.file.send", "nas.message.send", "nas.transfer", "neyvia.devices.files.send", "neyvia.comments.send",
    "neyvia.scroll.send", "neyvia.mobile.install", "neyvia.mobile.simulate", "codex.plugins.call",
    # Sign-ins, installs and the owner's own setup
    "neyvia.connections.connect", "neyvia.connections.install", "neyvia.connections.prove",
    "neyvia.marketplace.install", "neyvia.marketplace.update", "neyvia.marketplace.set", "neyvia.marketplace.rollback",
    "neyvia.marketplace.reinstall", "neyvia.marketplace.restore", "neyvia.marketplace.remove",
    "neyvia.agents.switch", "neyvia.browser.history_clear", "neyvia.browser.permission_answer",
    "neyvia.browser.promote", "neyvia.browser.task.resume",
    # Speaks or decides as Paul
    "neyvia.feedback.submit", "neyvia.video.vote", "neyvia.prompt.edit", "neyvia.nightshift.recap_seen",
    # Governance and multi-agent runs (Paul launches those)
    "neyvia.rsi.policy_set", "semantic.autonomy.admit", "semantic.autonomy.revoke", "neyvia.agents.work_adopt",
    "neyvia.parallel.start", "neyvia.parallel.stop", "neyvia.parallel.answer", "neyvia.parallel.ask",
    "neyvia.parallel.done", "neyvia.parallel.finish", "neyvia.parallel.merge", "neyvia.parallel.resolved",
    "neyvia.parallel.settle", "workspace.git.commit",
})


class FullAccessGrant(frozenset):
    """The explicit Full-access list, plus any other registered tool not in FULL_ACCESS_DENIED. Iterating still lists
    only the explicit names, so receipts and messages stay short."""

    def __contains__(self, name: object) -> bool:
        return frozenset.__contains__(self, name) or (isinstance(name, str) and name not in FULL_ACCESS_DENIED)


def full_access_grant(tools) -> FullAccessGrant:
    return FullAccessGrant(tool for tool in tools if tool not in FULL_ACCESS_DENIED)


def widen_full_access(mode: str, tools):
    """Only an absent selection denotes default Full; every supplied list is exact."""
    if tools is None:
        return full_access_grant(FULL_ACCESS_MUTATION_TOOLS) if mode == "full-access" else None
    return set(tools) - FULL_ACCESS_DENIED if mode == "full-access" else set(tools)


def normalize_permission_mode(payload: dict[str, Any]) -> str:
    """Read the explicit mode, falling back to the legacy workspace boolean."""

    if "permissionMode" in payload:
        mode = payload.get("permissionMode")
        if not isinstance(mode, str) or mode not in PERMISSION_MODES:
            raise ValueError("permissionMode must be read-only, workspace, or full-access.")
        return mode
    return "workspace" if payload.get("workspaceToolsAllowed") is True else "read-only"


def mutation_tools_for_mode(mode: str) -> tuple[str, ...]:
    if mode == "read-only":
        return ()
    if mode == "workspace":
        return WORKSPACE_MUTATION_TOOLS
    if mode == "full-access":
        return FULL_ACCESS_MUTATION_TOOLS + installed_mod_writes()
    raise ValueError("Unknown Native permission mode.")


def installed_mod_writes() -> tuple[str, ...]:
    """Installed app mods' file-writing actions (the Craft apps among them). Each runs the person's own linked app on
    this PC and writes where it is told, as terminal.exec runs commands, so it is a Full-access grant; external actions
    stay out. Without it a Native agent could plan a Craft job but never make the file."""
    from .module_plugins import manifests
    return tuple(sorted(action["name"] for row in manifests() for action in row["actions"]
                        if action.get("mutability") == "artifact_write" and action["name"] not in FULL_ACCESS_MUTATION_TOOLS))


def access_context(
    mode: str,
    *,
    environment: dict[str, Any] | None = None,
    preview: dict[str, Any] | None = None,
    granted_tools: list[str] | tuple[str, ...] | set[str] | None = None,
    mutations_allowed: bool = True,
    situation_interface: bool = True,
) -> dict[str, Any]:
    """Return compact, truthful effective-access and runtime capability facts."""

    environment = environment if isinstance(environment, dict) else {}
    if isinstance(environment.get("result"), dict):
        environment = environment["result"]
    # Match the gateway's effective grant, including its full-access membership
    # rule. Iterating FullAccessGrant only yields the explicit baseline; a
    # narrowed per-run set must remain narrowed.
    # A FullAccessGrant is already the gateway's effective broad grant; re-widening
    # it would iterate only its explicit names and narrow it.
    if isinstance(granted_tools, FullAccessGrant):
        baseline = granted_tools
    else:
        baseline = (set(granted_tools) if granted_tools is not None else
                    None if mode == "full-access" else set(mutation_tools_for_mode(mode)))
    allowed = ((baseline if isinstance(baseline, FullAccessGrant) else widen_full_access(mode, baseline))
               if mutations_allowed else set())
    broad_grant = isinstance(allowed, FullAccessGrant)
    executables = environment.get("executables") if isinstance(environment.get("executables"), dict) else {}
    shell_names = executables.get("shells") if isinstance(executables.get("shells"), dict) else {}
    powershell = bool(shell_names.get("powershell"))
    python = bool(executables.get("python") or environment.get("python"))
    preview = preview if isinstance(preview, dict) else {}
    available_shells = sorted(name for name, path in shell_names.items() if path)
    python_info = environment.get("python")
    python_executable = executables.get("python")
    if python_executable or environment.get("python"):
        available_shells.append("python")
    command_permission = "terminal.exec" in allowed
    workspace_root = str(environment.get("workspaceRoot") or "")
    return {
        "permissionMode": mode,
        "effectiveAccess": {
            "workspaceEdits": "workspace.write" in allowed,
            "localCommandExecution": command_permission,
            "defaultCommandCwd": workspace_root if command_permission else "",
            "cwdIsSandboxed": False if command_permission else None,
            "boundedFileTools": any(tool.startswith("workspace.") for tool in allowed),
        },
        "capabilities": {
            # Preserve the legacy permission-gated command booleans while
            # reporting host runtime availability independently.
            "powershellCommands": powershell and command_permission,
            "pythonCommands": python and command_permission,
            "powershellAvailable": powershell,
            "pythonAvailable": python,
            "commandExecutionPermitted": command_permission,
            "localCommandsMayAccessNetwork": command_permission,
            "previewInspection": preview.get("inspectAvailable"),
            "previewCapture": preview.get("captureAvailable"),
            # Read-only capture is allowed by the gateway with its output path
            # forced to the managed proof area. Availability is only a runtime
            # preflight; browser launch is verified when the tool is called.
            "previewCapturePermitted": not mutations_allowed or "preview.screenshot" in allowed,
            "previewCaptureManagedOnly": not mutations_allowed,
            "previewControlJourney": "preview.taste" in allowed,
            "browserInteraction": "workspace.browser" in allowed,
        },
        "toolRoutes": [
            {"purpose": "Inspect live operating system, workspace cwd, and installed executables",
             "toolId": "runtime.environment", "available": True},
            {"purpose": "Inspect fetched preview content",
             "toolId": "preview.inspect", "executionPermitted": True,
             "runtimeAvailable": preview.get("inspectAvailable")},
            {"purpose": "Capture a preview screenshot",
             "toolId": "preview.screenshot",
             "executionPermitted": not mutations_allowed or "preview.screenshot" in allowed,
             "runtimeAvailable": preview.get("captureAvailable"),
             "managedOutputOnly": not mutations_allowed,
             "runtimeAvailabilityNote": "Browser launch is verified at call time."},
            {"purpose": "Run a local command in the selected workspace",
             "toolId": "terminal.exec", "available": command_permission,
             "runtimeAvailable": bool(available_shells),
             "executionPermitted": command_permission,
             "defaultCwd": workspace_root if command_permission else "",
             "availableShells": available_shells if command_permission else [],
             "executables": {"powershell": shell_names.get("powershell") or "", "python": str(python_executable or (python_info.get("executable") if isinstance(python_info, dict) else python_info or ""))}},
            {"purpose": "Inspect and test a web page with a goal and bounded journey",
             "toolId": "preview.taste", "available": "preview.taste" in allowed,
             "requiredInputs": ["url", "goal", "journey"]},
            {"purpose": "Ordinary browser observation and interaction on approved origins",
             "toolIds": ["neyvia_situation", "neyvia.situation"], "available": bool(situation_interface),
             "approvedOriginsRequired": True, "mutationAvailable": "workspace.browser" in allowed},
        ],
        "grantedLocalTools": sorted(allowed),
        "localGrantPolicy": {
            "kind": "full-access-except-denied" if broad_grant else "listed-tools",
            "listedToolsExhaustive": not broad_grant,
            "deniedTools": sorted(FULL_ACCESS_DENIED) if broad_grant else [],
        },
        "managedConnectorMutations": False,
    }
