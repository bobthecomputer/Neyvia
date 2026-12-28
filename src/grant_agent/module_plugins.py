"""Trusted, repository-local optional modules; one manifest owns each action."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def confined(path: str, base=REPO) -> Path:
    target = (base / path).resolve()
    target.relative_to(base.resolve())
    if not target.is_file():
        raise ValueError("Module file is missing: " + path)
    return target


def shipped_manifests(repo):
    """The module manifests that came with this build. An update copies its files over the old ones and removes none, so
    an installed copy can still hold the folder of a mod that was renamed or dropped: only what its own file list names
    counts there. A source checkout has no such list; every folder in it does."""
    found = sorted((repo / "apps").glob("*/neyvia.module.json"))
    try:
        stamp = (repo / "backend-bundle-manifest.json").stat()
        named = _named_by_bundle(repo, stamp.st_mtime_ns, stamp.st_size)
    except (OSError, ValueError, AttributeError):
        named = frozenset()
    # A list without any mod is not one to go by. (Casefold: Windows keeps a folder's old spelling.)
    return [path for path in found if path.relative_to(repo).as_posix().casefold() in named] or found


@lru_cache(maxsize=4)
def _named_by_bundle(repo, _changed, _size):
    names = json.loads((repo / "backend-bundle-manifest.json").read_text(encoding="utf-8")).get("sourceHashes")
    return frozenset(name.casefold() for name in names or {})


def manifests(root=None):
    rows = []
    names = set()
    actions = set()
    selected = {}
    # Mods that ship in this build's apps/ folder are on unless the owner switched them off in the store; that
    # choice is saved in the workspace (SourceMarketplace.bundled_disabled) and survives restarts.
    disabled = set()
    if root:
        from .source_marketplace import SourceMarketplace
        market = SourceMarketplace(root)
        disabled = market.bundled_disabled()
    for path in shipped_manifests(REPO):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row["id"] in selected:
            raise ValueError("Duplicate repository module")
        selected[row["id"]] = (path, REPO, row["id"] not in disabled)
    if root:
        for item in market.catalog(cached=True, kind="mod")["items"]:
            if item["kind"] == "mod":
                base = Path(item["targetPath"])
                selected[item["id"]] = (base / "neyvia.module.json", base, item["state"] == "active")
    for path, base, enabled in selected.values():
        if base == REPO:
            rows.append(_checked(path, base, enabled, root, names, actions))
            continue
        # An installed mod whose manifest or files are broken (files deleted on disk, a copied manifest that still
        # names another mod's files) is left out, so it can't take every other tool call down with it. The store shows
        # such an item as changed on disk, and install refuses a manifest that names files its folder doesn't have.
        trial_names, trial_actions = set(names), set(actions)
        try:
            row = _checked(path, base, enabled, root, trial_names, trial_actions)
        except (ValueError, OSError, KeyError, TypeError, AttributeError):
            continue
        names.update(trial_names)
        actions.update(trial_actions)
        rows.append(row)
    return rows


def _checked(path, base, enabled, root, names, actions):
    """One mod's manifest, validated: identity, owned files on disk, typed actions. Raises on the first problem."""
    row = json.loads(path.read_text(encoding="utf-8"))
    if base != REPO:
        prefix = "apps/" + row["id"] + "/"
        row["files"] = [file.removeprefix(prefix) for file in row["files"]]
        for action in row["actions"]:
            action["file"] = action["file"].removeprefix(prefix)
    if row.get("schema") != "neyvia.module.v1" or not re.fullmatch(r"[a-z][a-z0-9-]*", row.get("id", "")):
        raise ValueError("Invalid module identity: " + str(path))
    if row["id"] in names:
        raise ValueError("Duplicate module: " + row["id"])
    names.add(row["id"])
    for key in ("name", "purpose", "files", "manual", "actions", "settings", "events", "dependencies", "ownerSurface"):
        if key not in row:
            raise ValueError("Module lacks " + key + ": " + row["id"])
    row["files"] = sorted(set(row["files"] + [path.relative_to(base).as_posix()]))
    for owned in row["files"]:
        confined(owned, base)
    for action in row["actions"]:
        # This namespace cannot replace core tools. Code is trusted installed
        # source, not user input, a download or an arbitrary Python import.
        name = action["name"]
        if not re.fullmatch(r"neyvia\.mod\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", name) or name in actions:
            raise ValueError("Invalid or duplicate mod action: " + name)
        actions.add(name)
        source = action["file"]
        if source not in row["files"] or not source.endswith(".py"):
            raise ValueError("Mod action must use owned Python source")
        if action.get("mutability") not in {"read", "artifact_write", "external_action"}:
            raise ValueError("Mod action must declare its actual mutability")
        if not re.fullmatch(r"[a-zA-Z_]\w*", action["function"]):
            raise ValueError("Invalid action function")
        schema = action["inputSchema"]
        if schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
            raise ValueError("Mod action needs a typed object input schema")
    row["optional"] = True
    if base != REPO:
        row["_base"] = str(base)
    if root:
        row["_enabled"] = enabled
    return row


def definitions(root=None):
    return [(action["name"].removeprefix("neyvia."), action["description"],
             action["inputSchema"]["properties"], action["inputSchema"].get("required", []))
            for row in manifests(root) for action in row["actions"]]


def mutability(name, root=None):
    return next(action["mutability"] for row in manifests(root) for action in row["actions"]
                if action["name"] == "neyvia." + name)


def _load(source, stamp, base, hashes=None):
    from .module_code import load
    return load(base, confined(source, Path(base)).relative_to(Path(base).resolve()), stamp, hashes)


def start_problem(descriptor, base, hashes, version, *, run):
    """Why this mod could not be used, in one line; empty when nothing was found. ``run``: load its main files the way a
    call does, which is for a mod the person has switched on; otherwise they are only read."""
    from . import module_code
    prefix = "apps/" + descriptor["id"] + "/"
    for action in descriptor.get("actions", []):
        source = str(action.get("file") or "").removeprefix(prefix) if isinstance(action, dict) else ""
        if not source.endswith(".py"):
            continue  # the mod's list of actions is judged where it is read
        if not run:
            problem = module_code.look(base, source, hashes)
        else:
            try:
                module = _load(source, version, base, hashes)
                problem = "" if callable(getattr(module, str(action.get("function")), None)) else \
                    f"{source} has no function {action.get('function')}"
            except (Exception, SystemExit) as error:  # noqa: BLE001 - whatever stops it would stop every call
                problem = f"{source} stops with {type(error).__name__}: {' '.join(str(error).split())[:300]}"
        if problem:
            return problem
    return ""


def dispatch(service, name, args):
    from .source_marketplace import SourceMarketplace
    market = SourceMarketplace(service.bus.root)
    # The catalog lock covers finding, checking and loading the action, so an install or update never swaps the
    # code under it; the action itself runs unlocked, so long mod work (a film export, a render) runs side by side.
    with market._lock():
        function = _resolve_locked(service, name)
    return function(args, root=service.bus.root)


def _resolve_locked(service, name):
    for row in manifests(service.bus.root):
        for action in row["actions"]:
            if action["name"] != "neyvia." + name:
                continue
            if row.get("_enabled") is False:
                if "_base" not in row:
                    raise ValueError(row["name"] + " is switched off. Switch it on in Marketplace > Installed to use it.")
                raise ValueError("Module is disabled or its installed source failed integrity: " + row["id"])
            base = Path(row.get("_base", REPO))
            source = confined(action["file"], base)
            hashes = None
            if "_base" in row:
                from .source_marketplace import SourceMarketplace, _file_digest
                saved = SourceMarketplace(service.bus.root)._load()["items"][row["id"]]
                # Cached catalog scans stay fast; executable bytes and their manifest
                # are checked uncached immediately before loading, even with a restored mtime.
                for relative in ("neyvia.module.json", action["file"]):
                    if _file_digest(base / relative) != saved["sourceHashes"].get(relative):
                        raise ValueError("Module installed source failed integrity: " + row["id"])
                version, hashes = saved["version"], saved["sourceHashes"]
            else:  # a file edited in place loads anew
                version = sorted((str(path), path.stat().st_mtime_ns) for path in source.parent.rglob("*.py"))
            module = _load(action["file"], version, base, hashes)
            return getattr(module, action["function"])
    raise ValueError("Unknown mod action: " + name)
