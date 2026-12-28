"""Game target detection and the mod workflow: find the engine and its modding surface, create a mod project, verify a package against the game, apply it to a disposable sandbox copy and run that copy headless.

The installed game is only ever read. Mods are written into the selected workspace, applied to a
sandbox copy under the workspace, and run there without a window. No DRM, anti-cheat, licence or
online-service code is touched; the detector only names what it sees on disk.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from .plain_names import loses
from .rea_formats import FormatError, Mapped, parse_pe

MAX_SANDBOX_BYTES = 2 * 1024 * 1024 * 1024
MOD_ID = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
BINARY_SUFFIXES = {".exe", ".dll", ".so", ".dylib", ".sys", ".scr", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi"}


# ---------------------------------------------------------------- detection

def detect_game(path: Path) -> dict:
    """Engine, version, layout and modding surface of a game folder (or its executable's folder)."""
    path = Path(path)
    folder = path if path.is_dir() else path.parent
    names = {child.name.lower(): child for child in _children(folder)}
    evidence, engine, version, layout, modding = [], None, None, {}, {}
    confidence = "observed"
    data_folders = [child for child in _children(folder) if child.is_dir() and child.name.endswith("_Data")]
    if "unityplayer.dll" in names or (data_folders and any((d / "globalgamemanagers").exists() or (d / "data.unity3d").exists() for d in data_folders)):
        engine = "unity"
        data = next((d for d in data_folders if (d / "Managed").is_dir() or (d / "globalgamemanagers").exists() or (d / "il2cpp_data").is_dir()), data_folders[0] if data_folders else None)
        evidence.append({"file": "UnityPlayer.dll" if "unityplayer.dll" in names else data.name, "observation": "Unity player layout"})
        version = _unity_version(folder, data, names)
        backend = "il2cpp" if (data and (data / "il2cpp_data").is_dir()) or "gameassembly.dll" in names else "mono" if data and (data / "Managed").is_dir() else "unknown"
        managed = sorted(p.name for p in (data / "Managed").glob("*.dll")) if data and (data / "Managed").is_dir() else []
        layout = {"dataFolder": str(data) if data else None, "scriptingBackend": backend, "managedAssemblies": managed[:400], "managedCount": len(managed),
                  "gameAssembly": "Assembly-CSharp.dll" if "Assembly-CSharp.dll" in managed else None, "streamingAssets": str(data / "StreamingAssets") if data and (data / "StreamingAssets").is_dir() else None,
                  "executable": next((str(p) for p in folder.glob("*.exe") if p.stem + "_Data" == (data.name if data else "")), None)}
        loaders = [name for name in ("BepInEx", "MelonLoader", "Mods", "QMods", "UserData") if (folder / name).is_dir()]
        if "winhttp.dll" in names or "version.dll" in names:
            loaders.append("doorstop-proxy-dll")
        modding = {"approaches": (["script-plugin (BepInEx/MelonLoader plugin: Harmony patches on managed methods)"] if backend == "mono" else
                                  ["script-plugin (BepInEx IL2CPP / MelonLoader with interop assemblies)"]) + ["asset-override (StreamingAssets or AssetBundle replacement)", "data-mod (if the game reads a Mods folder)"],
                   "loadersPresent": loaders, "modsFolder": str(folder / "BepInEx" / "plugins") if (folder / "BepInEx").is_dir() else str(folder / "Mods") if (folder / "Mods").is_dir() else None,
                   "inspectWith": ["neyvia.rea.managed on " + ("Assembly-CSharp.dll" if "Assembly-CSharp.dll" in managed else "the managed assemblies"), "neyvia.rea.managed_calls to find who calls a method"],
                   "note": "Code mods need a loader the player installs; Neyvia never writes into the game folder"}
    elif "builtin" in names and ("bin" in names or any(n in names for n in ("luanti.exe", "minetest.exe"))) and (folder / "builtin" / "init.lua").exists():
        engine = "luanti"
        exe = next((p for p in [folder / "bin" / "luanti.exe", folder / "bin" / "minetest.exe", folder / "luanti.exe", folder / "minetest.exe",
                                folder / "bin" / "luanti", folder / "bin" / "minetest"] if p.is_file()), None)
        evidence.append({"file": "builtin/init.lua", "observation": "Luanti/Minetest engine tree"})
        version = _version_info(exe) if exe else None
        games = sorted(p.name for p in (folder / "games").iterdir() if (p / "game.conf").exists()) if (folder / "games").is_dir() else []
        mods = sorted(p.name for p in (folder / "mods").iterdir() if (p / "mod.conf").exists() or (p / "init.lua").exists()) if (folder / "mods").is_dir() else []
        layout = {"executable": str(exe) if exe else None, "games": games, "mods": mods, "worlds": sorted(p.name for p in (folder / "worlds").iterdir() if (p / "world.mt").exists()) if (folder / "worlds").is_dir() else [],
                  "userPath": str(folder), "portable": True}
        modding = {"approaches": ["lua-mod (mods/<id>/mod.conf + init.lua + textures/)", "texture-pack", "game (games/<id>)"], "loadersPresent": ["built-in"],
                   "modsFolder": str(folder / "mods"), "manifest": "mod.conf (name, description, depends, optional_depends)", "enable": "world.mt: load_mod_<id> = true",
                   "headlessRun": "luanti.exe --server --world <dir> --gameid <game> --port <n> --logfile <log> --verbose", "api": "doc/lua_api.md"}
    elif any(n.endswith(".pck") for n in names) or _embedded_pck(folder, names):
        engine = "godot"
        pck = next((names[n] for n in names if n.endswith(".pck")), None)
        info = _godot_pck_header(pck) if pck else _embedded_pck(folder, names)
        evidence.append({"file": pck.name if pck else "executable", "observation": "Godot PCK header"})
        version = f"{info['major']}.{info['minor']}.{info['patch']}" if info else None
        layout = {"pck": str(pck) if pck else None, "pckFormat": info.get("packVersion") if info else None, "fileCount": info.get("fileCount") if info else None,
                  "encrypted": info.get("encrypted") if info else None, "executable": next((str(p) for p in folder.glob("*.exe")), None)}
        modding = {"approaches": ["pck-overlay (ProjectSettings.load_resource_pack or --main-pack with overriding resources)", "mod-loader (Godot Mod Loader addon when the game ships it)", "asset-override"],
                   "loadersPresent": [n for n in ("mods", "addons") if n in names], "modsFolder": str(folder / "mods") if "mods" in names else None,
                   "note": "Resources in a later-loaded PCK replace same-path resources; scripts need the game to load them"}
    elif "engine" in names and any((child / "Binaries").is_dir() and (child / "Content").is_dir() for child in _children(folder) if child.is_dir()):
        engine = "unreal"
        game_dir = next(child for child in _children(folder) if child.is_dir() and (child / "Binaries").is_dir() and (child / "Content").is_dir())
        paks = sorted(p.name for p in (game_dir / "Content" / "Paks").glob("*.pak")) if (game_dir / "Content" / "Paks").is_dir() else []
        exe = next((p for p in (game_dir / "Binaries" / "Win64").glob("*.exe")), None) if (game_dir / "Binaries" / "Win64").is_dir() else None
        evidence.append({"file": f"{game_dir.name}/Content/Paks", "observation": "Unreal Engine project layout"})
        version = _version_info(exe) if exe else None
        layout = {"project": game_dir.name, "paks": paks[:100], "executable": str(exe) if exe else None, "ue4ss": (game_dir / "Binaries" / "Win64" / "ue4ss").is_dir() or (game_dir / "Binaries" / "Win64" / "UE4SS.dll").exists()}
        modding = {"approaches": ["pak-mod (Content/Paks/~mods/*.pak, built with UnrealPak or retoc)", "script-mod (UE4SS Lua/C++ when installed)", "blueprint-mod"],
                   "loadersPresent": ["UE4SS"] if layout["ue4ss"] else [], "modsFolder": str(game_dir / "Content" / "Paks" / "~mods"), "note": "Pak mods need the matching engine version and cooked assets"}
    elif "gameinfo.txt" in names or any((child / "gameinfo.txt").exists() for child in _children(folder) if child.is_dir()):
        engine = "source"
        game_dir = folder if "gameinfo.txt" in names else next(child for child in _children(folder) if child.is_dir() and (child / "gameinfo.txt").exists())
        evidence.append({"file": f"{game_dir.name}/gameinfo.txt", "observation": "Source engine gameinfo"})
        layout = {"game": game_dir.name, "vpks": sorted(p.name for p in game_dir.glob("*.vpk"))[:100], "custom": (game_dir / "custom").is_dir()}
        modding = {"approaches": ["custom-folder (<game>/custom/<mod>/ with materials, models, scripts, maps)", "vpk"], "loadersPresent": ["built-in"], "modsFolder": str(game_dir / "custom")}
    elif "data.win" in names or "game.unx" in names:
        engine = "gamemaker"
        evidence.append({"file": "data.win", "observation": "GameMaker data file"})
        modding = {"approaches": ["data.win patch (UndertaleModTool)", "asset-override"], "loadersPresent": [], "modsFolder": None, "note": "Patching data.win rewrites the game data; keep an original"}
    elif "www" in names and ((folder / "www" / "js" / "rpg_core.js").exists() or (folder / "www" / "js" / "rmmz_core.js").exists() or (folder / "js" / "rmmz_core.js").exists()):
        engine = "rpgmaker"
        mz = (folder / "www" / "js" / "rmmz_core.js").exists() or (folder / "js" / "rmmz_core.js").exists()
        evidence.append({"file": "www/js", "observation": "RPG Maker " + ("MZ" if mz else "MV") + " runtime"})
        layout = {"generation": "MZ" if mz else "MV", "plugins": str(folder / "www" / "js" / "plugins")}
        modding = {"approaches": ["plugin (js/plugins/*.js registered in plugins.js)", "asset-override (img/, audio/, data/*.json)"], "loadersPresent": ["built-in"], "modsFolder": layout["plugins"]}
    elif "resources" in names and ((folder / "resources" / "app.asar").exists() or (folder / "resources" / "app").is_dir()):
        engine = "electron"
        asar = folder / "resources" / "app.asar"
        evidence.append({"file": "resources/app.asar" if asar.exists() else "resources/app", "observation": "Electron/NW packaged app"})
        layout = {"asar": str(asar) if asar.exists() else None, "appFolder": str(folder / "resources" / "app") if (folder / "resources" / "app").is_dir() else None}
        modding = {"approaches": ["asar-patch (extract, modify, repack; breaks integrity-checked apps)", "preload-injection where the app supports it"], "loadersPresent": [], "modsFolder": None,
                   "inspectWith": ["neyvia.rea.javascript on resources/app.asar"]}
    elif "love.dll" in names or any(n.endswith(".love") for n in names):
        engine = "love2d"
        evidence.append({"file": "love.dll", "observation": "LÖVE runtime"})
        modding = {"approaches": ["lua-override (unpack .love, replace files, repack)", "fused executable patch"], "loadersPresent": [], "modsFolder": None}
    elif "renpy" in names and (folder / "game").is_dir():
        engine = "renpy"
        evidence.append({"file": "renpy/", "observation": "Ren'Py runtime"})
        layout = {"archives": sorted(p.name for p in (folder / "game").glob("*.rpa"))[:50]}
        modding = {"approaches": ["script-mod (game/*.rpy files load alongside archives)", "asset-override"], "loadersPresent": ["built-in"], "modsFolder": str(folder / "game")}
    elif (folder / "data" / "core" / "info.json").exists() and "bin" in names:
        engine = "factorio"
        evidence.append({"file": "data/core/info.json", "observation": "Factorio data tree"})
        modding = {"approaches": ["lua-mod (zip with info.json, data.lua, control.lua)"], "loadersPresent": ["built-in"], "modsFolder": "%APPDATA%/Factorio/mods"}
    elif any(n.endswith(".jar") for n in names) and ("jre" in names or "runtime" in names or "lib" in names):
        engine = "java"
        evidence.append({"file": next(n for n in names if n.endswith(".jar")), "observation": "Java game with bundled runtime"})
        modding = {"approaches": ["jar-mod (classpath mod or loader such as Fabric/Forge where supported)", "asset-override (resource packs)"], "loadersPresent": [], "modsFolder": str(folder / "mods") if "mods" in names else None}
    elif any(n.endswith((".wad", ".pk3", ".ipk3")) for n in names) and any(n in names for n in ("gzdoom.exe", "zandronum.exe", "chocolate-doom.exe", "dsda-doom.exe", "woof.exe", "prboom-plus.exe")):
        engine = "doom"
        evidence.append({"file": next(n for n in names if n.endswith((".exe",)) and "doom" in n or n in ("gzdoom.exe", "zandronum.exe")), "observation": "Doom source port with IWAD"})
        modding = {"approaches": ["pwad/pk3 (maps, sprites, DECORATE/ZScript)"], "loadersPresent": ["built-in"], "modsFolder": str(folder), "headlessRun": None}
    elif (folder / "Data").is_dir() and any(p.suffix.lower() in {".esm", ".esp", ".esl"} for p in (folder / "Data").iterdir()):
        engine = "creation"
        evidence.append({"file": "Data/*.esm", "observation": "Bethesda Creation Engine data"})
        layout = {"plugins": sorted(p.name for p in (folder / "Data").iterdir() if p.suffix.lower() in {".esm", ".esp", ".esl"})[:100], "archives": sorted(p.name for p in (folder / "Data").glob("*.b*a"))[:50]}
        modding = {"approaches": ["plugin (.esp/.esl) + loose files or .ba2/.bsa", "script-extender plugins when installed"], "loadersPresent": [n for n in names if "se_loader" in n or n.startswith(("skse", "f4se"))], "modsFolder": str(folder / "Data")}
    else:
        exes = [p for p in folder.glob("*.exe")]
        if exes:
            engine = "native"
            confidence = "inferred"
            evidence.append({"file": exes[0].name, "observation": "Native executable; no known engine fingerprint"})
            version = _version_info(exes[0])
            archives = sorted(p.name for p in folder.rglob("*") if p.suffix.lower() in {".pak", ".pk3", ".vpk", ".bsa", ".ba2", ".dat", ".arc", ".bin", ".zip", ".rpa", ".uasset", ".assets"})[:60]
            layout = {"executables": [p.name for p in exes][:20], "assetArchives": archives}
            modding = {"approaches": ["asset-override when the engine reads loose files", "binary patch (last resort; respect the licence)"], "loadersPresent": [], "modsFolder": None,
                       "inspectWith": ["neyvia.rea.binary and neyvia.rea.strings on the executable to find file-loading paths"]}
    return {"path": str(folder), "engine": engine, "confidence": confidence if engine else "unknown", "version": version, "fingerprints": evidence, "layout": layout, "modding": modding,
            "limitations": ["Detection names on-disk fingerprints; protected or repacked builds may differ", "Modding approaches are the engine's usual routes, not a statement about this title's licence"]}


def read_game(path: Path) -> dict:
    """``detect_game`` in a reader process: it reads programs nobody vouches for, which must not hold up Neyvia."""
    from .read_apart import read_apart
    return read_apart("rea_game", "detect_game", str(path))


def _children(folder: Path):
    try:
        return sorted(folder.iterdir())
    except OSError:
        return []


def _version_info(exe: Path) -> str | None:
    try:
        with Mapped(exe) as mapped:
            parsed = parse_pe(mapped)
            info = parsed.get("versionInfo") or {}
            flat = info.get("flat") or {}
            return flat.get("ProductVersion") or flat.get("FileVersion") or (info.get("fixed") or {}).get("productVersion")
    except (FormatError, OSError):
        return None


def _unity_version(folder: Path, data: Path | None, names: dict) -> str | None:
    for candidate in ([data / "globalgamemanagers", data / "data.unity3d", data / "mainData"] if data else []):
        if candidate.exists():
            try:
                with candidate.open("rb") as stream:
                    head = stream.read(4096)
                match = re.search(rb"(20\d\d|[5-9]|\d{4})\.\d+\.\d+[abfp]\d+", head)
                if match:
                    return match.group(0).decode()
            except OSError:
                pass
    player = names.get("unityplayer.dll")
    return _version_info(player) if player else None


def _godot_pck_header(pck: Path) -> dict | None:
    try:
        with pck.open("rb") as stream:
            raw = stream.read(4 + 4 * 4 + 4 + 8 + 16 * 4 + 4)
        if raw[:4] != b"GDPC":
            return None
        pack_version, major, minor, patch = struct.unpack("<IIII", raw[4:20])
        if pack_version >= 2:
            flags, files_base = struct.unpack("<IQ", raw[20:32])
            file_count = struct.unpack("<I", raw[32 + 64:32 + 64 + 4])[0]
            return {"packVersion": pack_version, "major": major, "minor": minor, "patch": patch, "encrypted": bool(flags & 1), "fileCount": file_count}
        file_count = struct.unpack("<I", raw[20 + 64:20 + 64 + 4])[0]
        return {"packVersion": pack_version, "major": major, "minor": minor, "patch": patch, "encrypted": False, "fileCount": file_count}
    except (OSError, struct.error):
        return None


def _embedded_pck(folder: Path, names: dict) -> dict | None:
    for name, path in names.items():
        if name.endswith(".exe"):
            try:
                size = path.stat().st_size
                with path.open("rb") as stream:
                    stream.seek(max(0, size - 12))
                    tail = stream.read(12)
                if tail[-4:] == b"GDPC":
                    return {"packVersion": None, "major": None, "minor": None, "patch": None, "embedded": True, "fileCount": None, "encrypted": None}
            except OSError:
                continue
    return None


# ---------------------------------------------------------------- mod project creation

PACKAGE_FILE_LIMIT = 512 * 1024 * 1024
PACKAGE_TOTAL_LIMIT = 2 * 1024 * 1024 * 1024
PACKAGE_ENTRY_LIMIT = 20000
MANIFEST_LIMIT = 4 * 1024 * 1024
CAPTURE_LIMIT = 8 * 1024 * 1024


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _relative_ok(relative: str) -> bool:
    """True when a package/asset path is a plain relative POSIX path (no root, drive, '..' or empty segments)."""
    if not relative or relative.startswith("/") or ":" in relative or "\\" in relative or "\0" in relative:
        return False
    parts = relative.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _inside(base: Path, relative: str, what: str) -> Path:
    """Resolve `relative` under `base` and refuse anything that would land outside it (symlinks included)."""
    if not _relative_ok(relative):
        raise ValueError(f"{what} {relative!r} must be a relative path without '..', drive letters or a leading slash")
    base_resolved = base.resolve()
    candidate = (base_resolved / PurePosixPath(relative)).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError:
        raise ValueError(f"{what} {relative!r} resolves outside {base_resolved}")
    return base_resolved / PurePosixPath(relative)


def _zip_read(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """Read one archive entry with a hard decompressed-size cap (central-directory sizes can lie)."""
    chunks, total = [], 0
    with archive.open(name) as stream:
        while True:
            block = stream.read(min(1024 * 1024, limit + 1 - total))
            if not block:
                break
            total += len(block)
            if total > limit:
                raise ValueError(f"{name} decompresses past the {limit} byte limit")
            chunks.append(block)
    return b"".join(chunks)


def _zip_copy(archive: zipfile.ZipFile, name: str, destination: Path, limit: int) -> tuple[int, str]:
    """Stream one entry to disk with the same cap; returns (bytes, sha256). Removes a partial file on overflow."""
    digest, total = hashlib.sha256(), 0
    try:
        with archive.open(name) as stream, destination.open("wb") as out:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                total += len(block)
                if total > limit:
                    raise ValueError(f"{name} decompresses past the {limit} byte limit")
                digest.update(block)
                out.write(block)
    except ValueError:
        destination.unlink(missing_ok=True)
        raise
    return total, digest.hexdigest()


# A picture may be called golden_token.png; another kind of file with such a name, or one from a hidden folder, may hold a secret.
ASSET_SUFFIXES = frozenset(".png .jpg .jpeg .tga .bmp .gif .webp .dds .svg .ktx .wav .ogg .mp3 .flac .opus .m4a .obj .mtl .gltf .glb .fbx .dae .stl .b3d .x .blend "
                           ".ttf .otf .woff .woff2 .fnt .mp4 .webm .ogv".split())


def _asset_source(workspace: Path, value) -> Path:
    """The file an asset row names, judged by where it really is, so a link cannot carry a key into the project."""
    from .neyvia_rea import SENSITIVE_FILE, SENSITIVE_NAME
    from .owner_trust import _CREDENTIAL
    source, root = Path(str(value or "")).expanduser().resolve(), Path(workspace).resolve()
    parts = (source.relative_to(root) if source.is_relative_to(root) else source).parts
    if SENSITIVE_NAME.search(str(source)) or source.suffix.lower() not in ASSET_SUFFIXES and (
            SENSITIVE_FILE.search(str(source)) or _CREDENTIAL.search(str(source)) or any(part.startswith(".") for part in parts)):
        raise ValueError(f"Refused: {source.name} is in a private place or named like a password or key. Only pictures, sounds, models and fonts can come from there.")
    if source.is_file():
        with source.open("rb") as stream:
            if b"PRIVATE KEY-----" in stream.read(4096):  # a key under an ordinary name
                raise ValueError(f"Refused: {source.name} holds a private key, whatever its name says.")
    return source


def _game_path(value) -> Path:
    from .neyvia_rea import SENSITIVE_NAME
    path = Path(str(value)).expanduser().resolve()
    if SENSITIVE_NAME.search(str(path)):
        raise ValueError("Refused: gamePath is a private folder for keys or sign-ins, not a game")
    if not path.exists():
        raise ValueError("gamePath does not exist")
    return path


def create_mod(workspace: Path, args: dict) -> dict:
    from .neyvia_game_mods import chosen
    project = chosen(workspace, args["projectPath"])
    game_path = _game_path(args["gamePath"])
    mod_id = str(args.get("id") or "").strip()
    if not MOD_ID.fullmatch(mod_id):
        raise ValueError("id must be 2-48 chars: lowercase letter first, then lowercase letters, digits or _")
    name = str(args.get("name") or mod_id).strip()[:120]
    description = str(args.get("description") or "").strip()[:2000]
    kind = str(args.get("kind") or "data")
    if kind not in {"data", "script", "asset-override"}:
        raise ValueError("kind must be data, script or asset-override")
    if project.exists() and any(project.iterdir()):
        raise ValueError("projectPath must be a new or empty folder; existing mod projects are never overwritten")
    target = read_game(game_path)
    engine = str(args.get("engine") or target["engine"] or "generic")
    assets = args.get("assets") or []
    if not isinstance(assets, list) or len(assets) > 200:
        raise ValueError("assets must be a list of at most 200 {source, target} rows")
    sources = [_asset_source(workspace, row.get("source")) for row in assets]
    hook = args.get("hook") or {}
    project.mkdir(parents=True, exist_ok=True)
    written, notes = [], []

    def write(relative: str, content: bytes | str):
        path = _inside(project, relative, "project file")
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        written.append({"path": relative, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})

    copied_assets = []
    for row, source in zip(assets, sources):
        relative = str(row.get("target") or "").replace("\\", "/")
        if not source.is_file() or not _relative_ok(relative):
            raise ValueError(f"asset {row} must name an existing source file and a relative target path inside the project (no absolute paths, drive letters or '..')")
        _inside(project, relative, "asset target")
        if source.stat().st_size > 64 * 1024 * 1024:
            raise ValueError(f"asset {source.name} exceeds 64 MiB")
        write(relative, source.read_bytes())
        copied_assets.append({"source": str(source), "target": relative})
    install = _template(engine, project, mod_id, name, description, kind, target, hook, copied_assets, write, notes)
    manifest = {"schema": "neyvia.game-mod-project.v1", "id": mod_id, "name": name, "description": description, "kind": kind, "engine": engine,
                "game": {"path": str(game_path), "engine": target["engine"], "version": target["version"], "detectedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                "hook": hook or None, "assets": copied_assets, "install": install, "createdBy": "neyvia.gamedev.mod_create", "installed": False}
    write("neyvia-mod-project.json", json.dumps(manifest, indent=2))
    write("INSTALL.md", _install_markdown(manifest, install, notes))
    return {"ok": True, "projectPath": str(project), "manifest": manifest, "files": written, "notes": notes, "target": {k: target[k] for k in ("engine", "version", "confidence")}}


def _template(engine, project, mod_id, name, description, kind, target, hook, assets, write, notes) -> dict:
    textures = [a["target"] for a in assets if a["target"].lower().endswith((".png", ".jpg", ".tga"))]
    if engine == "luanti":
        texture = next((t for t in textures if t.startswith("textures/") and not t.endswith(("_icon.png", "_anim.png"))), None)
        icon = next((t for t in textures if t.startswith("textures/") and t.endswith("_icon.png")), None)
        anim = next((t for t in textures if t.startswith("textures/") and t.endswith("_anim.png")), None)
        if not texture:
            texture = f"textures/{mod_id}_block.png"
            write(texture, tiny_png(16, 16, seed=mod_id))
            notes.append("No texture asset given; a generated 16x16 placeholder was written (replace with a real asset, e.g. from Image Studio)")
        texture_name = PurePosixPath(texture).name
        # An icon becomes the inventory image; a vertical sprite sheet (square frames) becomes a second, animated node.
        extra_block = f'\n    inventory_image = "{PurePosixPath(icon).name}",' if icon else ""
        extra_nodes = ""
        if anim:
            width, height = struct.unpack(">II", (project / anim).read_bytes()[16:24])
            extra_nodes = f'''
core.register_node(modname .. ":glow", {{
    description = "{name} (animated)",
    tiles = {{{{name = "{PurePosixPath(anim).name}", animation = {{type = "vertical_frames", aspect_w = {width}, aspect_h = {width}, length = 1.0}}}}}},
    light_source = 8,
    groups = {{cracky = 3, oddly_breakable_by_hand = 2}},
}})'''
            notes.append(f"{anim} is a {height // max(width, 1)}-frame vertical sprite sheet, used by the animated node {mod_id}:glow")
        write("mod.conf", f"name = {mod_id}\ntitle = {name}\ndescription = {description or name}\ndepends = default\nauthor = Neyvia\n")
        write("init.lua", f'''-- {name}: generated by Neyvia (neyvia.gamedev.mod_create). Registers one node that uses the mod texture.
local modname = core.get_current_modname()
core.register_node(modname .. ":block", {{
    description = "{name}",
    tiles = {{"{texture_name}"}},{extra_block}
    groups = {{cracky = 3, oddly_breakable_by_hand = 2}},
    sounds = default and default.node_sound_stone_defaults and default.node_sound_stone_defaults() or nil,
}}){extra_nodes}
core.register_craft({{
    output = modname .. ":block",
    recipe = {{{{"default:cobble", "default:cobble"}}, {{"default:cobble", "default:cobble"}}}},
}})
core.log("action", "[" .. modname .. "] loaded: registered " .. modname .. ":block")
''')
        return {"modsFolder": "mods/<id>", "steps": [f"Copy the mod folder to <game>/mods/{mod_id}", f"In the world's world.mt add: load_mod_{mod_id} = true (or enable it in the world configuration screen)", "Start the world; /giveme " + mod_id + ":block"],
                "headless": {"command": "luanti.exe --server --world <world> --gameid <game> --port <n> --logfile <log> --verbose", "success": f'Mod "{mod_id}" loaded', "failure": "ModError"}}
    if engine == "unity":
        backend = (target.get("layout") or {}).get("scriptingBackend")
        if kind == "script":
            hook_type, hook_method = str(hook.get("type") or "UnityEngine.MonoBehaviour"), str(hook.get("method") or "Start")
            # The program file is named after it, so two mods named in another script must not both be NeyviaMod.dll.
            class_name = f"Mod_{mod_id}" if loses(name) else re.sub(r"[^A-Za-z0-9]", "", name) or "NeyviaMod"
            write(f"{class_name}.csproj", f'''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>netstandard2.1</TargetFramework>
    <AssemblyName>{class_name}</AssemblyName>
    <LangVersion>latest</LangVersion>
    <Nullable>disable</Nullable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="BepInEx.Core" Version="5.*" />
    <PackageReference Include="HarmonyX" Version="2.*" />
    <PackageReference Include="UnityEngine.Modules" Version="{(target.get("version") or "2022.3.0").split("f")[0]}" IncludeAssets="compile" />
  </ItemGroup>
  <ItemGroup>
    <Reference Include="Assembly-CSharp"><HintPath>{(target.get("layout") or {}).get("dataFolder") or "<game>_Data"}\\Managed\\Assembly-CSharp.dll</HintPath><Private>false</Private></Reference>
  </ItemGroup>
</Project>
''')
            write("Plugin.cs", f'''using BepInEx;
using HarmonyLib;

namespace {class_name}
{{
    [BepInPlugin("neyvia.{mod_id}", "{name}", "0.1.0")]
    public class Plugin : BaseUnityPlugin
    {{
        private void Awake()
        {{
            Logger.LogInfo("[{mod_id}] loaded; patching {hook_type}.{hook_method}");
            new Harmony("neyvia.{mod_id}").PatchAll();
        }}
    }}

    [HarmonyPatch(typeof({hook_type}), "{hook_method}")]
    static class {class_name}Patch
    {{
        // Postfix runs after the original; use Prefix (return false to skip) to replace it.
        static void Postfix()
        {{
            UnityEngine.Debug.Log("[{mod_id}] {hook_type}.{hook_method} ran");
        }}
    }}
}}
''')
            notes.append("Build with the .NET SDK (dotnet build); this PC has no SDK installed, so the project is source only here")
            notes.append(f"Hook chosen from neyvia.rea.managed evidence: {hook_type}.{hook_method}; verify the signature with rea.managed before building")
            return {"modsFolder": "BepInEx/plugins", "steps": ["Install BepInEx 5 into the game folder (player's choice; Neyvia does not install loaders)", f"dotnet build -c Release, copy {class_name}.dll to BepInEx/plugins/", "Run the game; BepInEx/LogOutput.log shows [" + mod_id + "] loaded"],
                    "headless": {"command": "<game>.exe -batchmode -nographics -logFile <log>", "success": f"[{mod_id}] loaded", "failure": "Exception"}, "scriptingBackend": backend}
        write("StreamingAssets/README.txt", f"Files in this folder overlay <game>_Data/StreamingAssets when the game reads them by path.\nMod: {name}\n")
        return {"modsFolder": "<game>_Data/StreamingAssets", "steps": ["Copy the StreamingAssets files over the game's StreamingAssets (keep backups)", "Start the game"], "headless": None, "scriptingBackend": backend}
    if engine == "godot":
        write("override.cfg", f"; {name}: project settings overrides loaded by Godot next to the executable\n[application]\nconfig/name=\"{name}\"\n")
        write("mod_manifest.json", json.dumps({"id": mod_id, "name": name, "description": description, "resources": [a["target"] for a in assets]}, indent=2))
        return {"modsFolder": "mods/ (or --main-pack)", "steps": ["Pack the resources into a .pck with the same res:// paths as the originals (godot --headless --export-pack)", "Load it after the main pack (mod loader, load_resource_pack or --main-pack)"], "headless": {"command": "<game>.exe --headless --quit", "success": None, "failure": "SCRIPT ERROR"}}
    if engine == "unreal":
        write("README-pak.txt", f"Build {mod_id}_P.pak from a cooked content folder with UnrealPak; place it in Content/Paks/~mods/.\n")
        return {"modsFolder": "<Project>/Content/Paks/~mods", "steps": ["Cook assets with the matching engine version", f"UnrealPak {mod_id}_P.pak -create=<list>", "Copy into Content/Paks/~mods/"], "headless": None}
    if engine == "rpgmaker":
        write(f"js/plugins/{mod_id}.js", f"/*:\n * @plugindesc {name}\n * @author Neyvia\n */\n(() => {{\n  console.log('[{mod_id}] loaded');\n}})();\n")
        return {"modsFolder": "www/js/plugins", "steps": [f"Copy js/plugins/{mod_id}.js", "Register it in js/plugins.js (status: true)"], "headless": None}
    write("overrides.json", json.dumps({"id": mod_id, "overrides": [{"target": a["target"], "source": a["target"]} for a in assets]}, indent=2))
    return {"modsFolder": None, "steps": ["Copy each override file to its target path inside the game (keep backups)"], "headless": None}


def _install_markdown(manifest: dict, install: dict, notes: list) -> str:
    lines = [f"# Install {manifest['name']} ({manifest['id']})", "", f"Target: {manifest['game']['engine'] or 'unknown engine'} {manifest['game']['version'] or ''} at `{manifest['game']['path']}`", "",
             f"Kind: {manifest['kind']}. Mods folder: `{install.get('modsFolder')}`", "", "## Steps", ""]
    lines += [f"{index}. {step}" for index, step in enumerate(install.get("steps") or [], start=1)]
    if install.get("headless"):
        lines += ["", "## Headless check", "", f"`{install['headless'].get('command')}`", "", f"Success marker: `{install['headless'].get('success')}`; failure marker: `{install['headless'].get('failure')}`"]
    if notes:
        lines += ["", "## Notes", ""] + [f"- {note}" for note in notes]
    lines += ["", "Neyvia never installs into the game folder: use `neyvia.gamedev.mod_sandbox` to try it on a disposable copy first.", ""]
    return "\n".join(lines)


def tiny_png(width: int, height: int, *, seed: str = "") -> bytes:
    """A deterministic 2-colour checker PNG (RGBA) with no external library; a visible placeholder, not art."""
    digest = hashlib.sha256(seed.encode()).digest()
    a, b = (digest[0], digest[1], digest[2], 255), (255 - digest[3], 255 - digest[4], 255 - digest[5], 255)
    rows = b""
    for y in range(height):
        row = b"\x00"
        for x in range(width):
            row += bytes(a if ((x // 4) + (y // 4)) % 2 == 0 else b)
        rows += row

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


# ---------------------------------------------------------------- verification

def verify_package(workspace: Path, args: dict) -> dict:
    from .neyvia_game_mods import chosen
    package = chosen(workspace, args["packagePath"])
    if not package.is_file() or package.suffix.lower() != ".zip":
        raise ValueError("packagePath must be a .zip produced by neyvia.gamedev.mod_pack")
    game_path = _game_path(args["gamePath"])
    target = read_game(game_path)
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
        if "neyvia-mod.json" not in names:
            raise ValueError("Package has no neyvia-mod.json manifest")
        manifest = json.loads(_zip_read(archive, "neyvia-mod.json", MANIFEST_LIMIT))
        if not isinstance(manifest, dict):
            raise ValueError("neyvia-mod.json must be a JSON object")
        problems, warnings, plan = [], [], []
        inner = None
        if "neyvia-mod-project.json" in names:
            try:
                candidate = json.loads(_zip_read(archive, "neyvia-mod-project.json", MANIFEST_LIMIT))
                inner = candidate if isinstance(candidate, dict) and candidate.get("schema") == "neyvia.game-mod-project.v1" else None
            except (ValueError, AttributeError):
                warnings.append({"file": "neyvia-mod-project.json", "warning": "project manifest is not valid JSON"})
        # mod_pack writes no outer kind; the project manifest (written by mod_create) is the authority, the outer manifest the fallback.
        package_kind = (inner or {}).get("kind") or manifest.get("kind")
        infos = archive.infolist()
        declared_total = sum(info.file_size for info in infos)
        if len(infos) > PACKAGE_ENTRY_LIMIT:
            problems.append({"file": "<package>", "problem": f"{len(infos)} entries exceed the {PACKAGE_ENTRY_LIMIT} entry budget"})
        if declared_total > PACKAGE_TOTAL_LIMIT:
            problems.append({"file": "<package>", "problem": f"declared contents ({declared_total} bytes) exceed the {PACKAGE_TOTAL_LIMIT} byte budget"})
        listed_rows = [row for row in (manifest.get("files") or []) if isinstance(row, dict) and isinstance(row.get("path"), str)]
        listed = {row["path"]: row for row in listed_rows}
        if len(listed) != len(listed_rows):
            problems.append({"file": "neyvia-mod.json", "problem": "manifest lists a path twice"})
        for info in infos:
            posix = info.filename
            parts = posix.split("/")
            if posix.startswith("/") or ".." in parts or ":" in posix or "\\" in posix:
                problems.append({"file": posix, "problem": "unsafe path"})
                continue
            if info.is_dir():
                continue
            if posix != "neyvia-mod.json" and posix not in listed:
                problems.append({"file": posix, "problem": "not listed in the package manifest (every payload file needs a manifest row with its hash)"})
            suffix = PurePosixPath(posix).suffix.lower()
            if suffix in BINARY_SUFFIXES and package_kind != "script" and not (target["engine"] == "rpgmaker" and suffix == ".js"):
                problems.append({"file": posix, "problem": f"executable content ({suffix}) in a non-script mod"})
            if info.file_size > 512 * 1024 * 1024:
                problems.append({"file": posix, "problem": "file over 512 MiB"})
            if info.compress_size and info.file_size / info.compress_size > 500 and info.file_size > 50 * 1024 * 1024:
                warnings.append({"file": posix, "warning": "very high compression ratio"})
        for path in listed:
            if path not in names:
                problems.append({"file": path, "problem": "listed in the package manifest but missing from the package"})
        project_manifest = manifest
        mod_id = str((inner or {}).get("id") or args.get("id") or "").strip()
        id_source = "project manifest" if (inner or {}).get("id") else "arguments" if args.get("id") else ""
        if not mod_id and "mod.conf" in names:
            match = re.search(rb"^\s*name\s*=\s*([A-Za-z0-9_]+)", _zip_read(archive, "mod.conf", MANIFEST_LIMIT), re.M)
            mod_id, id_source = (match.group(1).decode() if match else ""), "mod.conf"
        if not mod_id:
            mod_id = re.sub(r"[^a-z0-9_]", "_", package.stem.lower())[:48]
            if not MOD_ID.fullmatch(mod_id):
                mod_id = "mod_" + hashlib.sha256(package.stem.encode("utf-8")).hexdigest()[:12]
            id_source = "package name"
        if not MOD_ID.fullmatch(mod_id):
            # A package-controlled id must never shape install destinations: refuse instead of planning with it.
            problems.append({"file": id_source, "problem": f"mod id {mod_id!r} from the {id_source} is not a valid id (lowercase letter, then lowercase letters, digits or _; 2-48 chars)"})
            mod_id = "mod_invalid"
        files = [n for n in names if not n.endswith("/") and n != "neyvia-mod.json" and _relative_ok(n)]
        destination = _destination_plan(target, mod_id, files, inner or {})
        game_resolved = game_path.resolve()
        for row in destination["plan"]:
            if row["kind"] != "copy":
                continue
            try:
                Path(row["destination"]).resolve().relative_to(game_resolved)
            except ValueError:
                problems.append({"file": row["file"], "problem": f"install destination leaves the game folder: {row['destination']}"})
        plan.extend(destination["plan"])
        warnings.extend(destination["warnings"])
        for row in project_manifest.get("files") or []:
            if not isinstance(row, dict):
                continue
            if row.get("path") in names and _relative_ok(str(row.get("path"))):
                try:
                    actual = hashlib.sha256(_zip_read(archive, row["path"], PACKAGE_FILE_LIMIT)).hexdigest()
                except ValueError as error:
                    problems.append({"file": row["path"], "problem": str(error)})
                    continue
                if actual != row.get("sha256"):
                    problems.append({"file": row["path"], "problem": "hash differs from the package manifest"})
    verdict = "ok" if not problems else "refused"
    return {"ok": verdict == "ok", "verdict": verdict, "packagePath": str(package), "sha256": _file_sha256(package), "modId": mod_id,
            "target": {"path": str(game_path), "engine": target["engine"], "version": target["version"]}, "engineMatches": (inner or {}).get("engine") in {None, target["engine"]},
            "problems": problems, "warnings": warnings, "installPlan": plan, "dryRun": True, "installed": False,
            "limitations": ["Verification checks paths, sizes, hashes and the engine's mods-folder convention; it does not run the mod (use mod_sandbox + mod_run)"]}


def _destination_plan(target: dict, mod_id: str, files: list[str], inner: dict) -> dict:
    engine = target["engine"]
    folder = Path(target["path"])
    plan, warnings = [], []
    if engine == "luanti":
        base = folder / "mods" / (mod_id or "mod")
        plan = [{"file": f, "destination": str(base / f), "kind": "copy"} for f in files]
        if "mod.conf" not in files and "init.lua" not in files:
            warnings.append({"warning": "No mod.conf or init.lua at the package root; Luanti will not see a mod"})
        plan.append({"file": "world.mt", "destination": "<world>/world.mt", "kind": "append", "line": f"load_mod_{mod_id} = true"})
    elif engine == "unity":
        if inner.get("kind") == "script":
            plan = [{"file": f, "destination": str(folder / "BepInEx" / "plugins" / (mod_id or "mod") / f), "kind": "copy"} for f in files if f.lower().endswith(".dll")]
            if not plan:
                warnings.append({"warning": "Script mod package contains no built .dll; build it first"})
        else:
            data = (target.get("layout") or {}).get("dataFolder")
            plan = [{"file": f, "destination": str(Path(data or folder) / f) if f.startswith("StreamingAssets/") else str(folder / "Mods" / (mod_id or "mod") / f), "kind": "copy"} for f in files]
    elif engine == "source":
        game_dir = folder / (target.get("layout") or {}).get("game", "")
        plan = [{"file": f, "destination": str(game_dir / "custom" / (mod_id or "mod") / f), "kind": "copy"} for f in files]
    elif engine == "rpgmaker":
        plan = [{"file": f, "destination": str(folder / "www" / f), "kind": "copy"} for f in files]
    elif engine in {"godot", "unreal"}:
        mods_folder = (target.get("modding") or {}).get("modsFolder") or str(folder / "mods")
        plan = [{"file": f, "destination": str(Path(mods_folder) / f), "kind": "copy"} for f in files]
        warnings.append({"warning": f"{engine} mods must be packed (pck/pak) before the game loads them; loose files are staged only"})
    else:
        plan = [{"file": f, "destination": str(folder / f), "kind": "copy"} for f in files]
        warnings.append({"warning": "Unknown engine: files would overlay the game folder directly; review each destination"})
    return {"plan": plan, "warnings": warnings}


# ---------------------------------------------------------------- sandbox apply and run

def sandbox_apply(workspace: Path, args: dict) -> dict:
    """Copy the game (minimal or full) into a workspace sandbox and apply the verified package there. The real game is never written."""
    from .neyvia_game_mods import chosen
    from .neyvia_rea import SENSITIVE_NAME
    verification = verify_package(workspace, {"packagePath": args["packagePath"], "gamePath": args["gamePath"]})
    if not verification["ok"]:
        raise ValueError("Package refused by mod_verify: " + "; ".join(p["problem"] for p in verification["problems"][:5]))
    sandbox = chosen(workspace, args["sandboxPath"])
    game_path = Path(verification["target"]["path"])
    if sandbox.exists() and any(sandbox.iterdir()):
        raise ValueError("sandboxPath must be a new or empty folder")
    if game_path == sandbox or sandbox in game_path.parents or game_path in sandbox.parents:
        raise ValueError("The sandbox must be outside the game folder")
    engine = verification["target"]["engine"]
    if not engine:
        raise ValueError("gamePath does not look like a game, so nothing was copied. Name the folder the game is installed in")
    mode = str(args.get("copy") or "minimal")
    selected = _sandbox_selection(engine, game_path, mode)
    total = 0
    copied = 0
    sandbox.mkdir(parents=True, exist_ok=True)
    for source in selected:
        for directory, folders, files in os.walk(source, followlinks=False) if source.is_dir() else [(source.parent, [], [source.name])]:
            folders[:] = [f for f in folders if f not in {"worlds", "cache", ".git"} and not SENSITIVE_NAME.search(f)]
            for name in files:
                file = Path(directory) / name
                if SENSITIVE_NAME.search(str(file)) or not Path(os.path.realpath(file)).is_relative_to(game_path):
                    continue  # a sign-in file, or a link to something that is not part of the game
                try:
                    size = file.stat().st_size
                except OSError:
                    continue
                total += size
                if total > MAX_SANDBOX_BYTES:
                    raise ValueError("Sandbox copy exceeds 2 GiB; choose copy=minimal or a smaller target")
                destination = sandbox / file.relative_to(game_path)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, destination)
                copied += 1
    applied = []
    mod_id = verification["modId"]
    with zipfile.ZipFile(chosen(workspace, args["packagePath"])) as archive:
        for row in verification["installPlan"]:
            if row["kind"] != "copy":
                continue
            destination = Path(row["destination"])
            try:
                relative = destination.resolve().relative_to(game_path.resolve())
            except ValueError:
                raise ValueError(f"Install plan leaves the game folder: {destination}")
            target_path = _inside(sandbox, relative.as_posix(), "sandbox destination")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            size, digest = _zip_copy(archive, row["file"], target_path, PACKAGE_FILE_LIMIT)
            applied.append({"file": row["file"], "sandboxPath": str(target_path), "sha256": digest, "bytes": size})
    world = None
    if engine == "luanti":
        world = sandbox / "worlds" / "neyvia-sandbox"
        world.mkdir(parents=True, exist_ok=True)
        game_id = str(args.get("gameId") or next(iter((read_game(game_path).get("layout") or {}).get("games") or []), "minetest_game"))
        (world / "world.mt").write_text(f"gameid = {game_id}\nbackend = sqlite3\nplayer_backend = sqlite3\nauth_backend = sqlite3\nmod_storage_backend = sqlite3\nload_mod_{mod_id} = true\n", encoding="utf-8")
        (sandbox / "minetest.conf").write_text("server_announce = false\nbind_address = 127.0.0.1\nipv6_server = false\nenable_ipv6 = false\n", encoding="utf-8")
    receipt = {"schema": "neyvia.game-mod-sandbox.v1", "engine": engine, "game": str(game_path), "sandbox": str(sandbox), "copy": mode, "copiedFiles": copied, "copiedBytes": total,
               "package": {"path": str(chosen(workspace, args["packagePath"])), "sha256": verification["sha256"]}, "modId": mod_id, "applied": applied,
               "world": str(world) if world else None, "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "realGameTouched": False}
    (sandbox / "neyvia-sandbox.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    program, why = _engine_program(engine, sandbox)
    return {"ok": True, **receipt, "testRun": {"possible": bool(program), **({} if program else {"why": why})},
            "verification": {"verdict": verification["verdict"], "warnings": verification["warnings"]}}


def _sandbox_selection(engine: str, game_path: Path, mode: str) -> list[Path]:
    if mode == "full":
        return [game_path]
    if engine == "luanti":
        wanted = ["bin", "builtin", "games", "mods", "client", "textures", "fonts", "locale", "minetest.conf", "luanti.conf"]
        return [game_path / name for name in wanted if (game_path / name).exists()]
    if engine == "unity":
        return [game_path]
    return [game_path]


def _stop_process_tree(process) -> None:
    """Stop an owned child and its descendants by PID, so a windowless engine never outlives the run.

    A bare process.kill() only signals the direct child; on Windows the dedicated server can survive it
    and keep the capture pipe open, leaving the reader thread alive past this call. taskkill /T /F on this
    exact PID stops the owned tree and never touches an unrelated process.
    """
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        from .process_tree import stop_tree
        stop_tree(process.pid, process)
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass


def _engine_program(engine: str, sandbox: Path) -> tuple[Path | None, str]:
    """The program of a sandboxed game that this computer can start, or why there is none."""
    windows, exe = os.name == "nt", None
    if engine == "luanti":
        names = ("luanti.exe", "minetest.exe") if windows else ("luanti", "minetest")
        exe = next((p for p in (sandbox / "bin" / name for name in names) if p.is_file() and not p.is_symlink() and os.access(p, os.X_OK)), None)
        return exe, "Sandbox has no bin/luanti.exe" + ("" if windows else " that can start here: that program needs Windows. On this computer a test run needs a copy of the game with bin/luanti")
    if engine in {"unity", "godot"} and not windows:
        return None, f"Test runs of {engine} games need Windows. The mod can still be made, checked and packed here"
    if engine == "unity":
        exe = Path((read_game(sandbox).get("layout") or {}).get("executable") or "")
        return (exe if exe.is_file() else None), "Sandbox has no Unity player executable"
    if engine == "godot":
        return next((p for p in sandbox.glob("*.exe")), None), "Sandbox has no Godot executable"
    return None, f"Headless run is not defined for engine {engine!r}; run it yourself and inspect the log"


def sandbox_run(workspace: Path, args: dict) -> dict:
    """Run the sandboxed game headless (engine-specific flags, no window), capture its log and judge whether the mod loaded."""
    from .neyvia_game_mods import chosen
    sandbox = chosen(workspace, args["sandboxPath"])
    receipt_path = sandbox / "neyvia-sandbox.json"
    if not receipt_path.is_file():
        raise ValueError("sandboxPath has no neyvia-sandbox.json; run neyvia.gamedev.mod_sandbox first")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if not isinstance(receipt, dict) or receipt.get("schema") != "neyvia.game-mod-sandbox.v1":
        raise ValueError("neyvia-sandbox.json is not a Neyvia sandbox receipt")
    engine, mod_id = str(receipt.get("engine") or ""), str(receipt.get("modId") or "")
    if not MOD_ID.fullmatch(mod_id) or engine not in {"luanti", "unity", "godot"}:
        raise ValueError("sandbox receipt names an invalid mod id or engine")
    timeout = max(5, min(int(args.get("timeoutSeconds") or 60), 600))
    log = sandbox / "neyvia-run.log"
    sandbox_resolved = sandbox.resolve()
    exe, why = _engine_program(engine, sandbox)
    if not exe:
        raise ValueError(why)
    if engine == "luanti":
        port = int(args.get("port") or 30999)
        if not 1024 <= port <= 65535:
            raise ValueError("port must be 1024-65535")
        world = Path(str(receipt.get("world") or ""))
        try:
            world.resolve().relative_to(sandbox_resolved)
        except ValueError:
            raise ValueError("sandbox receipt points at a world outside the sandbox; refusing to run")
        if not (world / "world.mt").is_file():
            raise ValueError("sandbox world has no world.mt")
        found = re.search(r"^\s*gameid\s*=\s*([A-Za-z0-9_\-]+)\s*$", (world / "world.mt").read_text(encoding="utf-8"), re.M)
        if not found:
            raise ValueError("sandbox world.mt has no gameid")
        game_id = found.group(1)
        command = [str(exe), "--server", "--world", str(world), "--gameid", game_id, "--port", str(port), "--logfile", str(log), "--verbose", "--config", str(sandbox / "minetest.conf")]
        success_marker, failure_markers, ready_marker = f'Mod "{mod_id}" loaded', ("ModError", "Failed to load and run script", "Error loading mod"), "listening on"
        cwd = sandbox / "bin"
    elif engine == "unity":
        command = [str(exe), "-batchmode", "-nographics", "-logFile", str(log)]
        success_marker, failure_markers, ready_marker = f"[{mod_id}] loaded", ("Exception", "Error"), "Setting up"
        cwd = sandbox
    else:  # godot
        command = [str(exe), "--headless", "--quit"]
        success_marker, failure_markers, ready_marker = None, ("SCRIPT ERROR", "ERROR:"), None
        cwd = sandbox
    started = time.time()
    for stale in (log, sandbox / "neyvia-run.stdout.log"):
        try:
            stale.unlink()
        except OSError:
            pass
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    process = subprocess.Popen(command, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    output = bytearray()
    dropped = [0]
    import threading
    capture = threading.Lock()

    def pump():
        # read1 returns what is available instead of blocking for a full 4 KiB block, so markers are seen as they are printed.
        # The engine fills the pipe on this thread while the marker loop drains the same bytearray, so every change is
        # serialised under one lock: an unsynchronised resize interleaved with a decode is a native race, not just stale text.
        for chunk in iter(lambda: process.stdout.read1(65536), b""):
            with capture:
                if len(output) < CAPTURE_LIMIT:
                    room = CAPTURE_LIMIT - len(output)
                    output.extend(chunk[:room])
                    dropped[0] += max(0, len(chunk) - room)
                else:
                    dropped[0] += len(chunk)  # keep draining so the engine never blocks on a full pipe
    reader = threading.Thread(target=pump, name="game-run-capture", daemon=True)
    reader.start()
    stopped_by = "exit"
    ready_at = None
    while process.poll() is None:
        with capture:
            text = output.decode("utf-8", "replace")
        if ready_marker and ready_marker in text:
            ready_at = ready_at or time.time()
            if success_marker is None or success_marker in text or time.time() - ready_at > 3:
                stopped_by = "ready-marker"
                break
        if any(marker in text for marker in failure_markers) and (time.time() - started) > 3:
            stopped_by = "failure-marker"
            break
        if time.time() - started > timeout:
            stopped_by = "timeout"
            break
        time.sleep(0.25)
    killed = process.poll() is None
    if killed:
        _stop_process_tree(process)
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        _stop_process_tree(process)
    if process.stdout is not None:
        try:
            process.stdout.close()
        except OSError:
            pass
    reader.join(timeout=10)
    with capture:
        text = output.decode("utf-8", "replace")
        captured = bytes(output)
    (sandbox / "neyvia-run.stdout.log").write_bytes(captured)
    try:
        with log.open("rb") as stream:
            text += "\n--- logfile ---\n" + stream.read(CAPTURE_LIMIT).decode("utf-8", "replace")
    except OSError:
        pass
    loaded = (success_marker in text) if success_marker else None
    failed = [marker for marker in failure_markers if marker in text]
    excerpt = [line for line in text.splitlines() if (success_marker and success_marker in line) or any(m in line for m in failure_markers) or f"[{mod_id}]" in line
               or (ready_marker and ready_marker in line) or (f"{os.sep}{mod_id}{os.sep}" in line and "script" in line.lower()) or (f"{mod_id}_" in line and " is " in line)][:40]
    (sandbox / "neyvia-run.json").write_text(json.dumps({"command": command, "exitCode": None if killed else process.returncode, "stoppedBy": stopped_by, "modLoaded": loaded, "failures": failed, "excerpt": excerpt,
                                                         "durationMs": int((time.time() - started) * 1000), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=2), encoding="utf-8")
    return {"ok": bool(loaded) and not failed, "modId": mod_id, "engine": engine, "command": command, "exitCode": None if killed else process.returncode, "stoppedBy": stopped_by, "modLoaded": loaded,
            "failures": failed, "excerpt": excerpt, "logPath": str(log), "receiptPath": str(sandbox / "neyvia-run.json"), "durationMs": int((time.time() - started) * 1000),
            "outputBytes": len(captured), "outputDropped": dropped[0], "window": False, "realGameTouched": False}


def sandbox_receipt(workspace: Path, args: dict) -> dict:
    """Observe a sandbox: its apply receipt and the last headless run, without starting anything."""
    from .neyvia_game_mods import chosen
    sandbox = chosen(workspace, args["sandboxPath"])
    receipt_path = sandbox / "neyvia-sandbox.json"
    if not receipt_path.is_file():
        raise ValueError("sandboxPath has no neyvia-sandbox.json; run neyvia.gamedev.mod_sandbox first")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    run_path = sandbox / "neyvia-run.json"
    run = json.loads(run_path.read_text(encoding="utf-8")) if run_path.is_file() else None
    film_path = sandbox / "neyvia-film.json"
    film = json.loads(film_path.read_text(encoding="utf-8")) if film_path.is_file() else None
    applied_present = all(Path(row["sandboxPath"]).is_file() for row in receipt.get("applied") or [])
    return {"ok": True, "sandbox": str(sandbox), "engine": receipt.get("engine"), "modId": receipt.get("modId"), "game": receipt.get("game"), "package": receipt.get("package"),
            "appliedFiles": len(receipt.get("applied") or []), "appliedPresent": applied_present, "world": receipt.get("world"), "createdAt": receipt.get("createdAt"),
            "run": run, "film": film, "logs": {name: (sandbox / name).stat().st_size for name in ("neyvia-run.log", "neyvia-run.stdout.log") if (sandbox / name).is_file()},
            "realGameTouched": False}
