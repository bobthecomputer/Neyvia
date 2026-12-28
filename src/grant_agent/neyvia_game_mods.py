"""Workspace-only mod inventories and portable packages; never install into a game."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import zipfile

TEXT = {"type": "string"}
MAX_FILES = 2000
MAX_BYTES = 256 * 1024 * 1024
DEFINITIONS = [
    ("gamedev.mod_inspect", "Inventory a workspace mod project with source hashes; skips hidden/build folders and refuses links. No installation.", {"projectPath": TEXT}, ["projectPath"]),
    ("gamedev.mod_pack", "Package selected source assets into a new ZIP with a hash-bound manifest. Never overwrite or install into a game.", {"projectPath": TEXT, "files": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": MAX_FILES}, "path": TEXT, "game": TEXT}, ["projectPath", "files", "path", "game"]),
    ("gamedev.mod_target", "Detect an installed game's engine, version, data layout and modding surface (loaders, mods folder, manifest, enable step, headless run) by reading its folder; nothing is written.", {"gamePath": TEXT}, ["gamePath"]),
    ("gamedev.mod_create", "Start a mod project in the workspace for a detected game: engine-specific skeleton (Luanti mod.conf+init.lua+textures, Unity BepInEx/Harmony plugin source or StreamingAssets overlay, Godot/Unreal/RPG Maker templates), copied assets, neyvia-mod-project.json and INSTALL.md. Never writes into the game.",
     {"projectPath": TEXT, "gamePath": TEXT, "id": {"type": "string", "description": "lowercase identifier, e.g. night_glow"}, "name": TEXT, "description": TEXT,
      "kind": {"type": "string", "enum": ["data", "script", "asset-override"]}, "engine": {"type": "string", "description": "Override the detected engine"},
      "assets": {"type": "array", "items": {"type": "object", "properties": {"source": TEXT, "target": TEXT}, "required": ["source", "target"]}, "description": "Files to copy in, e.g. Image Studio textures -> textures/<id>_block.png"},
      "hook": {"type": "object", "properties": {"type": TEXT, "method": TEXT}, "description": "Script mods: the managed Type and method to patch (from neyvia.rea.managed evidence)"}}, ["projectPath", "gamePath", "id"]),
    ("gamedev.mod_verify", "Dry-run a packed mod ZIP against a game: safe paths, no stray executables, manifest hashes, engine match and the exact install plan (destination per file, enable line). Installs nothing.", {"packagePath": TEXT, "gamePath": TEXT, "id": TEXT}, ["packagePath", "gamePath"]),
    ("gamedev.mod_sandbox", "Copy the game into a new workspace sandbox folder (minimal engine files by default) and apply a verified mod package there with a receipt; the real game folder is never touched. testRun says whether mod_run can start it on this computer.",
     {"packagePath": TEXT, "gamePath": TEXT, "sandboxPath": TEXT, "copy": {"type": "string", "enum": ["minimal", "full"]}, "gameId": {"type": "string", "description": "Luanti: game to load (default first installed game)"}}, ["packagePath", "gamePath", "sandboxPath"]),
    ("gamedev.mod_run", "Run the sandboxed game headless (no window: Luanti dedicated server, Unity -batchmode -nographics, Godot --headless), capture its log, stop when ready and report whether the mod loaded with the exact log lines. Unity and Godot need Windows; on a Mac or Linux only a Luanti folder with its own bin/luanti runs.",
     {"sandboxPath": TEXT, "timeoutSeconds": {"type": "integer", "minimum": 5, "maximum": 600}, "port": {"type": "integer"}}, ["sandboxPath"]),
    ("gamedev.mod_film", "Film a Luanti mod inside the real game client with no window on the person's screen (virtual display in WSL): a showcase of the mod's own nodes, its items in the hotbar, a smooth camera orbit or given shots; returns the MP4, stills and the engine's own log lines.",
     {"sandboxPath": TEXT, "modPath": TEXT, "out": TEXT, "seconds": {"type": "number", "minimum": 2, "maximum": 120}, "width": {"type": "integer"}, "height": {"type": "integer"}, "fps": {"type": "integer"},
      "radius": {"type": "integer", "description": "Showcase plaza radius in nodes"}, "timeOfDay": {"type": "number"}, "hotbar": {"type": "boolean"},
      "build": {"type": "array", "items": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"}, "node": TEXT}}, "description": "Your own scene: nodes at positions (y=1 is the first layer above ground)"},
      "shots": {"type": "array", "items": {"type": "object", "properties": {"seconds": {"type": "number"}, "keys": {"type": "array", "items": TEXT}, "turn": {"type": "number"}, "tilt": {"type": "number"}}}, "description": "Camera moves: held keys (w a s d space shift) and degrees of turn/tilt per shot"},
      "start": {"type": "object", "description": "{pos: {x,y,z}, yaw, pitch} of the first frame"}, "stills": {"type": "array", "items": {"type": "number"}}}, []),
    ("gamedev.mod_receipt", "Observe a sandbox: the apply receipt (package hash, applied files present, world) and the last headless run (modLoaded, failures, excerpt) without starting anything.", {"sandboxPath": TEXT}, ["sandboxPath"]),
]
REA_GAME_OPS = frozenset({"mod_target", "mod_create", "mod_verify", "mod_sandbox", "mod_run", "mod_receipt", "mod_film"})
SKIP = {".git", ".agent_control", ".neyvia", "node_modules", "__pycache__", ".venv", "target", "build", "dist"}


def scoped(workspace, value, base=None):
    root = Path(workspace).resolve()
    raw = Path(str(value)).expanduser()
    raw = raw if raw.is_absolute() else Path(base or root) / raw
    # Check the unresolved chain too: resolving first would hide internal links.
    for part in (raw, *raw.parents):
        if part.resolve() == root:
            break
        if part.is_symlink() or part.is_junction():
            raise ValueError("Mod paths cannot use symbolic links or junctions")
    path = raw.resolve()
    if not path.is_relative_to(root):
        raise ValueError("Mod files must stay inside the selected workspace")
    return path


def chosen(workspace, value, base=None):
    """The project, package or test folder a call names. The person's own window may name any folder, by the rule for a
    game project (neyvia_gamedev.project_path); a chat stays inside the workspace."""
    from .browser_site_policy import current_chat
    from .local_caller import ASKED_BY_PERSON
    if ASKED_BY_PERSON.get() is not True or current_chat():
        return scoped(workspace, value)
    from .neyvia_gamedev import project_path
    path = Path(str(value)).expanduser()
    return project_path(workspace, base / path if base else path)


def source(project, name):
    if not isinstance(name, str) or "\\" in name or ":" in name:
        raise ValueError("Use relative forward-slash mod paths")
    relative = PurePosixPath(name)
    if relative.is_absolute() or any(p in {"..", ".", ""} or p.startswith(".") for p in name.split("/")):
        raise ValueError("Unsafe or hidden mod path")
    if name == "neyvia-mod.json" or any(p in SKIP for p in relative.parts):
        raise ValueError("Reserved or build-file mod path")
    path = scoped(project, name)
    if not path.is_file() or path.suffix.lower() in {".pem", ".key", ".dpapi"}:
        raise ValueError("Select an ordinary, non-credential mod source file")
    return path


def inspect(workspace, args):
    project = chosen(workspace, args["projectPath"])
    if not project.is_dir():
        raise ValueError("Mod project folder does not exist")
    rows, total = [], 0
    for directory, folders, files in os.walk(project, followlinks=False):
        folders[:] = sorted(n for n in folders if not n.startswith(".") and n not in SKIP)
        for folder in folders:
            scoped(project, Path(directory) / folder)
        for name in sorted(files):
            if name.startswith(".") or Path(name).suffix.lower() in {".pem", ".key", ".dpapi", ".zip"} or name == "neyvia-mod.json":
                continue
            path = source(project, (Path(directory) / name).relative_to(project).as_posix())
            size = path.stat().st_size
            total += size
            if len(rows) >= MAX_FILES or total > MAX_BYTES:
                raise ValueError("Mod inventory exceeds 2000 files or 256 MiB; select a smaller project")
            rows.append({"path": path.relative_to(project).as_posix(), "bytes": size,
                         "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    hint = "godot" if (project / "project.godot").is_file() else "unity" if (project / "Assets").is_dir() else "unspecified"
    return {"ok": True, "projectPath": str(project), "files": rows, "totalBytes": total, "engineHint": hint}


def pack(workspace, args):
    project = chosen(workspace, args["projectPath"])
    output = chosen(workspace, args["path"], project)  # in the person's window a name alone goes into the project
    game, names = str(args.get("game") or "").strip(), args.get("files")
    if not game or len(game) > 200:
        raise ValueError("Name the target game (at most 200 characters)")
    if not isinstance(names, list) or not 1 <= len(names) <= MAX_FILES:
        raise ValueError("Select 1–2000 mod files")
    if len(set(names)) != len(names):
        raise ValueError("Mod file selection contains duplicates")
    if output.suffix.lower() != ".zip" or output.exists():
        raise ValueError("Choose a new .zip export; existing files are never overwritten")
    entries, total = [], 0
    for name in names:
        path = source(project, name)
        if path.stat().st_size + total > MAX_BYTES:
            raise ValueError("Mod package exceeds 256 MiB")
        data = path.read_bytes()
        total += len(data)
        if total > MAX_BYTES:
            raise ValueError("Mod sources grew beyond the package budget")
        entries.append((name, data))
    manifest = {"schema": "neyvia.game-mod.v1", "game": game, "installed": False,
                "files": [{"path": n, "bytes": len(d), "sha256": hashlib.sha256(d).hexdigest()} for n, d in entries]}
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output.open("xb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries:
                archive.writestr(name, data)
            archive.writestr("neyvia-mod.json", json.dumps(manifest, indent=2))
    except Exception:
        # Leave any partial artifact for inspection; never silently delete source/output.
        raise
    return {"ok": True, "path": str(output), "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "manifest": manifest, "installed": False}


def call(workspace, name, args):
    if name in REA_GAME_OPS:
        from . import rea_game
        if name == "mod_target":
            from .neyvia_rea import guard_path
            return {"ok": True, **rea_game.read_game(guard_path(args["gamePath"]))}
        if name == "mod_film":
            from . import rea_game_film
            return rea_game_film.film(workspace, args)
        return {"mod_create": rea_game.create_mod, "mod_verify": rea_game.verify_package,
                "mod_sandbox": rea_game.sandbox_apply, "mod_run": rea_game.sandbox_run, "mod_receipt": rea_game.sandbox_receipt}[name](workspace, args)
    return inspect(workspace, args) if name == "mod_inspect" else pack(workspace, args)
