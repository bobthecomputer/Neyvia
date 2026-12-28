"""Developer-source apps and mods on the existing marketplace catalog and host.

Source snapshots are local owner installs, never signed-package attestations.
They are immutable, content addressed and activated by the existing atomic/file-lock helpers.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import posixpath
import re
import secrets
import shutil
import stat
import subprocess
import threading
import urllib.request
import urllib.error
import base64
import time
import uuid
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import compat, tool_discovery
from .durability import atomic_write_json
from .state_recovery import read_quietly, read_saved

LIMIT = 200_000_000
IGNORE = {".git", ".claude", ".codex", ".agents", ".openai", "node_modules", ".venv", "venv", "__pycache__", "dist", ".neyvia", ".agent_control"}
COMMANDS = frozenset("source_marketplace_" + op + "_command" for op in ("list", "get", "install", "reinstall", "restore", "set", "update", "read", "remove", "updates", "rollback"))
EXAMPLES = Path(__file__).resolve().parents[2] / "apps"
# Folders a mod or app may not be installed from: this install's own source, plus any the owner lists.
LIVE_ROOTS = [EXAMPLES.parent] + [Path(p) for p in os.environ.get("NEYVIA_LIVE_SOURCE_ROOTS", "").split(os.pathsep) if p]
ICON_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
ICON_LIMIT = 96_000
APP_DATA_LIMIT = 5_000_000  # characters, as in a browser
DEFINITIONS = [
    ("marketplace.list", "Read installed developer-source apps and mods with manuals, contracts and saved lifecycle state.", {}, []),
    ("marketplace.get", "Read one installed source app or mod's current immutable version and lifecycle state.", {"id": {"type": "string"}}, ["id"]),
    ("marketplace.install", "Install a trusted local folder or GitHub git URL into an immutable private snapshot; no dependency installs. A GitHub install is pinned to the commit its ref points at (recorded with a sha256 of the files); pass sha256 to refuse anything else. The item must declare the Neyvia API it supports.",
     {"source": {"type": "string"}, "catalogId": {"type": "string"}, "ref": {"type": "string"}, "sha256": {"type": "string"}}, []),
    ("marketplace.set", "Turn an installed source app or mod, or a mod built into this build, on or off, protecting active dependencies. A built-in mod stays off after restarts until it is turned on again.",
     {"id": {"type": "string"}, "enabled": {"type": "boolean"}}, ["id", "enabled"]),
    ("marketplace.reinstall", "Restore installed files from their saved commit and SHA-256. Never moves to a newer source version.",
     {"id": {"type": "string"}}, ["id"]),
    ("marketplace.update", "Update one item. preview=true shows the new commit and every file added, removed or changed without installing; a git item then updates only with that commit. Prior versions and the enabled state are kept.",
     {"id": {"type": "string"}, "preview": {"type": "boolean"}, "commit": {"type": "string"}, "sha256": {"type": "string"}}, ["id"]),
    ("marketplace.read", "Read an installed item's executable manual and declared contracts without running its code.",
     {"id": {"type": "string"}}, ["id"]),
    ("marketplace.remove", "Remove a disabled source app or mod that nothing depends on; its snapshots move aside, recoverable.",
     {"id": {"type": "string"}}, ["id"]),
    ("marketplace.restore", "Restore a removed app or mod's saved, hash-checked copy, switched off. Preserves saved versions for rollback; downloads nothing.",
     {"id": {"type": "string"}}, ["id"]),
    ("marketplace.rollback", "Go back to the version installed before the current one. Its saved copy is re-hashed and must still match; the on/off state is kept, and rolling back again returns to the newer version.",
     {"id": {"type": "string"}}, ["id"]),
]


def _copied(relative, named_in="its neyvia.app.json or neyvia.module.json"):
    """Refuse a file the item needs when its folder or the file itself is never copied (IGNORE): the item would install without it."""
    parts = Path(relative).parts
    left_out = next((part for part in parts if part in IGNORE or part.startswith(".env")), None)
    if left_out:
        kind, example = ("file", "") if left_out == parts[-1] else ("folder", ', for example to "www",')
        raise ValueError(f'It needs {relative}, but Neyvia never copies a {kind} named "{left_out}". '
                         f"Rename that {kind}{example} and use the new name in {named_in}.")


class _FirstPage(HTMLParser):
    """The app's own files that its first page loads by itself."""

    def __init__(self):
        super().__init__()
        self.files = []

    def handle_starttag(self, tag, attrs):
        address = dict(attrs).get({"script": "src", "link": "href", "img": "src"}.get(tag)) or ""
        try:
            parts = urlsplit(address)
        except ValueError:
            return
        if parts.path and not parts.scheme and not parts.netloc and not parts.path.startswith("/"):
            self.files.append(unquote(parts.path))


def _asks(item):
    """The Neyvia services an item says it uses. Anything that is not a plain name asks for nothing."""
    services = item.get("services")
    return [name for name in services if isinstance(name, str) and name.strip()] if isinstance(services, list) else []


def access_text(item):
    """What an installed item can really reach, in the words the store shows. The declared services are only what its
    maker says; nothing holds an app or mod to them."""
    if item["kind"] == "mod":
        return "Everything you can do in Neyvia and on this PC. Its code runs inside Neyvia, as you."
    if item.get("apart"):
        return "Nothing of Neyvia's. It runs apart, without your sign-in, and keeps its own data." + (
            " This version asks for more. To allow that, remove it and add it again." if _asks(item) else "")
    return "Everything you can do in Neyvia, because it runs with your sign-in."


def apart_key(item, username):
    """The secret in an apart app's address: one for each account, so that nobody meets what another keeps in the app."""
    secret = hmac.new(item["apart"].encode(), str(username or "").strip().casefold().encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(secret)[:32].decode()


def _inside(root, relative):
    target = (root / relative).resolve()
    target.relative_to(root.resolve())
    return target


API_BASE = "https://api.github.com"
CODELOAD_BASE = "https://codeload.github.com"
_HEX40 = re.compile(r"[0-9a-f]{40}")


def _github_opener():
    # Embedded/conda Python can lack a usable default CA file. TLS stays verified
    # with the runtime's installed CA bundle as well as the OS trust store.
    from .outgoing import opener
    return opener(_GitHubRedirect())


def _github_hosts():
    # Overridable only through these module constants (the evidence script points them at a local stand-in).
    return {urlsplit(base).hostname for base in (API_BASE, CODELOAD_BASE)} | {"github.com"}


_GITHUB_AUTH_CACHE = {}
_GITHUB_AUTH_LOCK = threading.Lock()


def _github_headers():
    """Anonymous by default for public repos; the owner's existing GitHub CLI login is reused unless
    NEYVIA_GITHUB_ANONYMOUS=1. No new token store, no secret output, nothing in snapshots."""
    headers = {"User-Agent": "neyvia-source-marketplace"}
    if os.environ.get("NEYVIA_GITHUB_ANONYMOUS") == "1":
        return headers
    # Cache failures too: a missing/locked credential helper must not stall every
    # list. Environment changes invalidate it; CLI sign-in changes age out shortly.
    context = hashlib.sha256(json.dumps([os.environ.get(name) for name in
        ("PATH", "GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR", "GH_HOST")]).encode()).hexdigest()
    with _GITHUB_AUTH_LOCK:
        known = _GITHUB_AUTH_CACHE.get(context)
        if known and time.monotonic() < known[0]:
            return dict(known[1])
        try:
            executable = tool_discovery.which("gh")
            if executable:
                credentials = subprocess.run([executable, "auth", "token", "--hostname", "github.com"], capture_output=True,
                    text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if credentials.returncode == 0 and credentials.stdout.strip():
                    headers["Authorization"] = "Bearer " + credentials.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass  # Public sources remain usable; private cards explain missing access.
        _GITHUB_AUTH_CACHE.clear()
        _GITHUB_AUTH_CACHE[context] = (time.monotonic() + (60 if "Authorization" in headers else 15), dict(headers))
    return headers


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        target = urlsplit(url)
        local = urlsplit(API_BASE).scheme != "https"
        if (target.scheme != "https" and not local) or target.hostname not in _github_hosts():
            raise ValueError("GitHub archive redirect escaped the allowed host")
        redirected = super().redirect_request(request, fp, code, message, headers, url)
        if redirected:
            redirected.remove_header("Authorization")
        return redirected


_HASH_CACHE = {}
_HASH_CACHE_LOCK = threading.Lock()
PRIVATE_SOURCE_REASON = "This app's source is private or gone. Sign in to GitHub with access, or pick another app."
_ACCESS_CACHE = {}


def source_access_reason(source):
    """Check private catalog access without downloading code; cache only a short-lived result."""
    headers = _github_headers()
    if not headers.get("Authorization"):
        return PRIVATE_SOURCE_REASON
    key = (API_BASE, source, hashlib.sha256(headers["Authorization"].encode()).hexdigest())
    known = _ACCESS_CACHE.get(key)
    if known and time.monotonic() - known[0] < 60:
        return known[1]
    repository = source.removeprefix("https://github.com/")
    try:
        with _github_opener().open(urllib.request.Request(API_BASE + "/repos/" + repository, headers=headers), timeout=10):
            reason = None
    except urllib.error.HTTPError as exc:
        reason = PRIVATE_SOURCE_REASON if exc.code in {401, 403, 404} else "GitHub couldn't check this source. Try Refresh."
    except (OSError, ValueError):
        reason = "Couldn't reach GitHub. Try Refresh."
    _ACCESS_CACHE[key] = (time.monotonic(), reason)
    return reason


def _file_digest(path: Path, *, cached=False) -> str:
    stamp = path.stat()
    key = (str(path), stamp.st_size, stamp.st_mtime_ns)
    if cached:
        with _HASH_CACHE_LOCK:
            known = _HASH_CACHE.get(key)
        if known is not None:
            return known
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with _HASH_CACHE_LOCK:
        if len(_HASH_CACHE) >= 4096:
            _HASH_CACHE.clear()
        _HASH_CACHE[key] = digest
    return digest


# Re-parsing every example manual on every store read was the real cost behind the slow Installed list:
# cl_to_manual over ~20 manuals takes seconds. Cache successful parses by their exact text; a manual that
# changed has different text and parses again, so the cache never masks an edited or invalid manual.
_CL_PARSES: dict[str, object] = {}
_CL_PARSES_LOCK = threading.Lock()
_CL_PARSED = object()


def _parse_cl(text):
    from .cl.manuals import cl_to_manual
    with _CL_PARSES_LOCK:
        cached = _CL_PARSES.get(text)
    if cached is _CL_PARSED:
        return
    cl_to_manual(text)
    with _CL_PARSES_LOCK:
        _CL_PARSES[text] = _CL_PARSED


# A source folder's description is re-read (descriptor JSON, manual text, contracts JSON and the CL parse) on
# every store list, which is what made the Installed list load slowly. Cache by the folder plus the descriptor,
# manual and contract mtimes; an edited manifest/manual/contract changes a mtime and is described again.
_DESCRIBE_CACHE: dict[tuple[str, int, int, int], dict] = {}
_DESCRIBE_CACHE_LOCK = threading.Lock()


def _tree(root, *, cached=False):
    files = []
    total = 0
    candidates = []
    for directory, folders, names in os.walk(root, followlinks=False):
        folders[:] = sorted(folder for folder in folders if folder not in IGNORE and not folder.startswith(".env"))
        for folder in folders:
            path = Path(directory) / folder
            if path.is_symlink() or path.is_junction():
                raise ValueError("Source packages must not contain symbolic links or junctions")
        candidates.extend(Path(directory) / name for name in names if not name.startswith(".env"))
    for path in sorted(candidates):
        relative = path.relative_to(root)
        if IGNORE.intersection(relative.parts) or any(part.startswith(".env") for part in relative.parts):
            continue
        if path.is_symlink() or path.is_junction():
            raise ValueError("Source packages must not contain symbolic links or junctions")
        if path.is_file():
            total += path.stat().st_size
            if total > LIMIT:
                raise ValueError("Source package exceeds 200 MB")
            files.append((relative.as_posix(), _file_digest(path, cached=cached)))
    return files


class SourceMarketplace:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.store = self.root / ".agent_control/source-marketplace"
        self.index = self.store / "catalog.json"

    def _saved(self):
        # Every tool call asks for this list, so a damaged one may not stop them all.
        empty = {"schema": "neyvia.source-marketplace.v1", "items": {}}
        return read_saved(self.index, self.root, "The list of mods you added could not be read, so it starts empty. Their files are still there: add "
                          "them again in the Store, and switch off again what you had switched off.", instead=empty,
                          whole=lambda saved: isinstance(saved.get("items"), dict)) or empty

    def _load(self):
        data = self._saved()
        self._place(data)
        return data

    def _place(self, data):
        """An item's files are the checked copy in this data folder. A list that came with its folder from another path
        names the old one: there the item would stop when the old folder goes, or run what somebody changes in it. True
        when an entry was corrected; one whose copy here is missing or not what was recorded stays as it is."""
        corrected = False
        for table, field, folder in (("items", "targetPath", "items"), ("removed", "recoveryPath", "removed")):
            rows = data.get(table)
            for identity, item in rows.items() if isinstance(rows, dict) else ():
                saved, version = str(item.get(field) or ""), str(item.get("version") or "")
                if not re.fullmatch(r"[a-z][a-z0-9-]*", str(identity)) or not re.fullmatch(r"[0-9a-f]{20}", version):
                    continue
                name = identity if table == "items" else re.split(r"[\\/]", saved)[-1]
                if name in {"", ".", ".."}:
                    continue
                here = self.store / folder / name
                files = here / "versions" / version
                right = str(files if table == "items" else here)
                try:
                    if saved != right and files.is_dir() and dict(_tree(files, cached=True)) == item["sourceHashes"]:
                        item[field], corrected = right, True
                except (ValueError, OSError, KeyError):
                    continue
        return corrected

    def correct_places(self):
        """When the service starts: save the corrected list, so a check of every file is needed only once."""
        if not self.index.is_file():
            return
        with self._lock():
            data = self._saved()
            if self._place(data):
                atomic_write_json(self.index, data)

    def _lock(self):
        from .module_marketplace import _module_file_lock
        self.store.mkdir(parents=True, exist_ok=True)
        return _module_file_lock(self.store / ".catalog")

    # Mods built into this build (apps/*/neyvia.module.json) run without an install. The owner can still switch one
    # off: the choice is a small list saved next to the catalog, read by module_plugins.manifests on every dispatch.
    def bundled_disabled(self, read=read_quietly):
        # Keep fallback choices in the same atomic catalog as source membership.
        # Older installs stored only these choices in a separate file.
        current = self._load().get("bundledDisabled")
        if isinstance(current, list):
            return {item for item in current if isinstance(item, str)}
        value = read(self.store / "bundled-mods.json", self.root, "The list of mods that you switched off could not be read, so they are on "
                             "again. Switch them off again in the Store.", whole=lambda saved: isinstance(saved.get("disabled", []), list)) or {}
        return {item for item in value.get("disabled", []) if isinstance(item, str)}

    def bundled_mods(self):
        """{id: (folder, manifest)} for every mod that ships in this build's apps/ folder."""
        from .module_plugins import shipped_manifests
        rows = {}
        for path in shipped_manifests(EXAMPLES.parent) if EXAMPLES.is_dir() else []:
            try:
                manifest = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(manifest.get("id"), str):
                rows[manifest["id"]] = (path.parent, manifest)
        return rows

    def _enabled_map(self, data):
        """Whether each known item is on: installed items by their saved state, built-in mods unless switched off."""
        disabled = self.bundled_disabled()
        enabled = {identity: identity not in disabled for identity in self.bundled_mods()}
        enabled.update({identity: bool(item.get("enabled")) and self._project(item)["state"] == "active"
                        for identity, item in data["items"].items()})
        return enabled

    def _set_bundled(self, data, identity, enabled):
        folder, manifest = self.bundled_mods()[identity]
        on = self._enabled_map(data)
        if enabled:
            blocked = [dep for dep in manifest.get("dependencies", []) if not on.get(dep)]
        else:
            dependants = {row_id: row.get("dependencies", []) for row_id, (_, row) in self.bundled_mods().items()}
            dependants.update({row_id: row.get("dependencies", []) for row_id, row in data["items"].items()})
            blocked = [row_id for row_id, deps in dependants.items() if identity in deps and on.get(row_id)]
        if blocked:
            raise ValueError(("Turn these on first: " if enabled else "These need it, so turn them off first: ") + ", ".join(sorted(blocked)))
        disabled = self.bundled_disabled(read_saved)
        disabled = disabled - {identity} if enabled else disabled | {identity}
        data["bundledDisabled"] = sorted(disabled)
        atomic_write_json(self.index, data)
        return self._bundled_row(identity)

    def _bundled_row(self, identity, bundled=None, item=None):
        folder, manifest = (bundled or self.bundled_mods())[identity]
        if item is None:
            try:
                item = self._describe(folder)
            except (ValueError, OSError):
                item = {"id": identity, "name": manifest.get("name", identity), "kind": "mod", "summary": manifest.get("purpose", ""),
                        "dependencies": manifest.get("dependencies", []), "services": [], "contracts": [], "compat": compat.check(manifest)}
        row = {key: item[key] for key in ("id", "name", "kind", "summary", "dependencies", "services")}
        on = identity not in self.bundled_disabled()
        return {**self._present(row, {**item, "source": str(folder)}, folder, bundled=True), "state": "active" if on else "disabled",
                "access": "everything", "accessText": access_text(item),
                "source": str(folder), "origin": "bundled", "builtIn": True, "contracts": item.get("contracts", []),
                "compat": item.get("compat") or compat.check(manifest), "moduleId": identity}

    def _resolve_commit(self, owner, repo, ref, headers):
        """The full commit id a branch, tag or HEAD points at now. A 40-character id is used as is."""
        if _HEX40.fullmatch(ref):
            return ref
        url = API_BASE + "/repos/" + owner + "/" + repo + "/commits/" + urllib.request.quote(ref, safe="/")
        request = urllib.request.Request(url, headers={**headers, "Accept": "application/vnd.github.sha"})
        try:
            with _github_opener().open(request, timeout=30) as response:
                commit = response.read(100).decode("ascii", "replace").strip()
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403, 404}:
                raise ValueError(PRIVATE_SOURCE_REASON) from exc
            raise ValueError("GitHub could not find " + ref + " in " + owner + "/" + repo + " (HTTP " + str(exc.code) + ")")
        if not _HEX40.fullmatch(commit):
            raise ValueError("GitHub did not return a commit id for " + ref)
        return commit

    def _source(self, source, ref, staging):
        """Returns (folder, pin). A GitHub source is resolved to one commit first and downloaded by that
        commit, so what is installed never depends on where a branch points later. Folders have no pin."""
        if source.startswith("https://"):
            match = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?", source)
            if not match or not re.fullmatch(r"[\w./-]+", ref) or ".." in ref:
                raise ValueError("Use a GitHub HTTPS git URL and an explicit branch, tag or commit")
            headers = _github_headers()
            commit = self._resolve_commit(match[1], match[2], ref, headers)
            if "Authorization" in headers:
                url = API_BASE + "/repos/" + match[1] + "/" + match[2] + "/zipball/" + commit
            else:
                url = CODELOAD_BASE + "/" + match[1] + "/" + match[2] + "/zip/" + commit
            archive = staging / "source.zip"
            opener = _github_opener()
            archive_hash = hashlib.sha256()
            try:
                response = opener.open(urllib.request.Request(url, headers=headers), timeout=60)
            except urllib.error.HTTPError as exc:
                if exc.code in {401, 403, 404}:
                    raise ValueError(PRIVATE_SOURCE_REASON) from exc
                raise ValueError("GitHub couldn't download this source. Try again later.") from exc
            with response, archive.open("wb") as out:
                if int(response.headers.get("Content-Length") or 0) > LIMIT:
                    raise ValueError("Git source download exceeds 200 MB")
                size = 0
                while size < LIMIT:
                    chunk = response.read(min(65536, LIMIT - size))
                    if not chunk:
                        break
                    out.write(chunk)
                    archive_hash.update(chunk)
                    size += len(chunk)
                if size == LIMIT:
                    raise ValueError("Git source reached the 200 MB download limit")
            extracted = staging / "extracted"
            with zipfile.ZipFile(archive) as package:
                if sum(item.file_size for item in package.infolist()) > LIMIT:
                    raise ValueError("Expanded git source exceeds 200 MB")
                for item in package.infolist():
                    _inside(extracted, item.filename)
                    if IGNORE.intersection(Path(item.filename).parts) or any(part.startswith(".env") for part in Path(item.filename).parts):
                        continue
                    if stat.S_ISLNK(item.external_attr >> 16):
                        raise ValueError("Git source contains a symbolic link")
                    package.extract(item, extracted)
            roots = list(extracted.iterdir())
            if len(roots) != 1 or not roots[0].is_dir():
                raise ValueError("Git source needs one repository root")
            return roots[0], {"commit": commit, "track": ref, "archiveSha256": archive_hash.hexdigest()}
        root = Path(source).expanduser().resolve()
        bundled = root.is_relative_to(EXAMPLES)  # this build's own example apps and mods
        for forbidden in LIVE_ROOTS:
            if root.is_relative_to(forbidden.resolve()) and not bundled:
                raise ValueError("Live Neyvia source is outside this install scope")
        if not root.is_dir():
            raise ValueError("Source folder is missing")
        return root, None

    def _describe(self, source):
        app = source / "neyvia.app.json"
        mod = source / "neyvia.module.json"
        if app.is_file() == mod.is_file():
            raise ValueError("Source needs exactly one neyvia.app.json or neyvia.module.json")
        descriptor = json.loads((app if app.is_file() else mod).read_text(encoding="utf-8"))
        identity = descriptor.get("instance") if app.is_file() else descriptor.get("id")
        if app.is_file() and re.fullmatch(r"[0-9][0-9a-f]{31}", str(identity)):
            identity = "app-" + identity  # Neyvia gave its own new apps such a number; the app itself keeps it
        if not isinstance(identity, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", identity):
            raise ValueError("Source item needs a unique lowercase instance/id")
        manual = descriptor.get("sourceManual", descriptor.get("manual", "manual.cl"))
        if not manual.endswith(".cl"):
            manual = "manual.cl"
        contract = descriptor.get("contract", "host-contract.json")
        entry = (descriptor.get("webRoot", "www") + "/index.html") if app.is_file() else ""
        for needed in (manual, contract, entry):
            _copied(needed)
        if not _inside(source, manual).is_file() or not _inside(source, contract).is_file():
            raise ValueError("Source item needs its executable .cl manual and contracts JSON")
        descriptor_file = app if app.is_file() else mod
        key = (str(source), descriptor_file.stat().st_mtime_ns, _inside(source, manual).stat().st_mtime_ns,
               _inside(source, contract).stat().st_mtime_ns)
        with _DESCRIBE_CACHE_LOCK:
            cached = _DESCRIBE_CACHE.get(key)
        if cached is not None:
            return dict(cached)
        text = _inside(source, manual).read_text(encoding="utf-8")
        if app.is_file() and descriptor.get("standard") == "CL-1.1" and text.startswith("L app v1"):
            if not all(re.search(r"^" + tag + r"(?:\s|:)", text, re.MULTILINE) for tag in ("G", "A")):
                raise ValueError("App manual needs observer goals and public actions")
        else:
            _parse_cl(text)
        checks = json.loads(_inside(source, contract).read_text(encoding="utf-8"))
        if mod.is_file():
            # The files a mod names are relative to its folder (apps/<id>/... also works). A copied manifest that still
            # names another mod's files would install a mod whose actions can't load, so it is refused here.
            prefix = "apps/" + identity + "/"
            listed = [entry for entry in descriptor.get("files", []) if isinstance(entry, str)]
            listed += [action.get("file") for action in descriptor.get("actions", []) if isinstance(action, dict) and isinstance(action.get("file"), str)]
            for needed in listed:
                _copied(needed.removeprefix(prefix))
            missing = sorted({entry for entry in listed if not _inside(source, entry.removeprefix(prefix)).is_file()})
            if missing:
                raise ValueError("The mod names files its folder doesn't have: " + ", ".join(missing[:5])
                                 + ". List them relative to the mod's folder, or as " + prefix + "...")
        dependencies = descriptor.get("dependencies", [])
        if not isinstance(dependencies, list) or any(not isinstance(dep, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", dep) or dep == identity for dep in dependencies):
            raise ValueError("Dependencies must be other source item IDs")
        if entry and not _inside(source, entry).is_file():
            raise ValueError("App needs its declared static web entry point")
        result = {"id": identity, "name": descriptor.get("name", identity), "kind": "app" if app.is_file() else "mod",
            "summary": descriptor.get("purpose", descriptor.get("summary", "")), "manual": manual, "contract": contract,
            "contracts": checks.get("checks", []), "entrypoint": entry, "dependencies": dependencies,
            "services": descriptor.get("services", []), "descriptor": descriptor, "compat": compat.check(descriptor)}
        with _DESCRIBE_CACHE_LOCK:
            _DESCRIBE_CACHE[key] = dict(result)  # the caller adds an install's own fields to what it gets
        return result

    def _stage(self, source, ref, staging, expected_id=None, sha256=None):
        """Download or read a source and validate it. Nothing is installed or recorded yet."""
        local, pin = self._source(source, ref, staging)
        item = self._describe(local)
        if item["compat"]["status"] != "compatible":
            raise ValueError(item["id"] + ": " + item["compat"]["message"])
        from .module_marketplace import ModuleMarketplace
        if (ModuleMarketplace(self.root).module_root / item["id"]).is_dir():
            raise ValueError("Source identity conflicts with an installed signed package")
        if expected_id and item["id"] != expected_id:
            raise ValueError("Update changed item identity")
        if item["entrypoint"] and not sha256:  # a copy asked for by its hash, like a repair, is already known
            page = _FirstPage()
            page.feed(_inside(local, item["entrypoint"]).read_text(encoding="utf-8", errors="replace"))
            for name in page.files:
                _copied(posixpath.normpath(posixpath.join(posixpath.dirname(item["entrypoint"]), name)), item["entrypoint"])
        files = _tree(local)
        full = hashlib.sha256(json.dumps(files).encode()).hexdigest()
        if sha256 and sha256.lower() != full:
            raise ValueError("The source does not match the expected sha256 (got " + full + ")")
        if pin:
            pin = {**pin, "treeSha256": full}
        return local, item, files, full, pin

    def diff(self, installed_hashes, files):
        """What changes between the installed snapshot and a candidate: plain path lists."""
        old, new = dict(installed_hashes), dict(files)
        return {"added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new)),
                "changed": sorted(path for path in set(old) & set(new) if old[path] != new[path])}

    def install(self, source, ref="HEAD", expected_id=None, sha256=None, *, catalog_entry=None):
        staging = self.store / "staging" / uuid.uuid4().hex
        staging.mkdir(parents=True)
        try:
            return self._install(staging, source, ref, expected_id, sha256, catalog_entry=catalog_entry)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _install(self, staging, source, ref, expected_id, sha256, *, from_version=None, catalog_entry=None, pin_track=None):
        local, item, files, full, pin = self._stage(source, ref, staging, expected_id, sha256)
        if pin and pin_track:
            pin["track"] = pin_track
        if catalog_entry and catalog_entry.get("hostAdapter"):
            from .marketplace_host_adapters import adapt_html, adapt_script
            adapt_html(item["id"], catalog_entry, _inside(local, item["entrypoint"]).read_bytes())
            adapt_script(catalog_entry, _inside(local, "www/app.js").read_bytes())
        version = full[:20]
        target = self.store / "items" / item["id"] / "versions" / version
        with self._lock():
            data = self._load()
            previous = data["items"].get(item["id"], {})
            if from_version is not None and previous.get("version") != from_version:
                raise ValueError("This item changed since the update was reviewed. Preview it again.")
            if previous and previous["kind"] != item["kind"]:
                raise ValueError("Reinstall cannot change an app into a mod or a mod into an app")
            if previous.get("enabled") and any(not self._enabled_map(data).get(dep) for dep in item["dependencies"]):
                raise ValueError("Update requires active dependencies")
            if target.exists() and dict(_tree(target)) != dict(files):
                # Never reactivate a damaged content-addressed copy, including on reinstall.
                aside = self.store / "removed" / (item["id"] + "-damaged-" + uuid.uuid4().hex)
                aside.parent.mkdir(parents=True, exist_ok=True)
                target.rename(aside)
            if not target.exists():
                payload = staging / "payload"
                for relative, digest in files:
                    destination = payload / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(local / relative, destination)
                    if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                        raise ValueError("Source changed during snapshot; retry install")
                target.parent.mkdir(parents=True, exist_ok=True)
                payload.rename(target)
            if item["kind"] == "mod" and version != previous.get("version"):
                # A mod that is on is loaded once now, as its next call would; one that is off is only read, because its
                # code first runs when the person switches it on.
                self._starts(item, target, dict(files), version, run=bool(previous.get("enabled")))
            # A git source is stored by its commit, never by the branch name it was asked for.
            item.update(source=source, ref=pin["commit"] if pin else ref, version=version,
                        previousVersion=previous.get("version") if previous.get("version") != version else previous.get("previousVersion"),
                        enabled=previous.get("enabled", False), targetPath=str(target), sourceHashes=dict(files),
                        # Which commit or folder ref each saved version came from, so a rollback restores it too.
                        versionRefs={**previous.get("versionRefs", {}), version: pin["commit"] if pin else ref})
            if pin:
                item["pin"] = pin
                item["versionPins"] = {**previous.get("versionPins", {}), version: dict(pin)}
            if previous.get("catalogId"):
                item["catalogId"] = previous["catalogId"]
            for key in ("hostAdapter", "launchQuery"):
                if previous.get(key):
                    item[key] = previous[key]
            if catalog_entry:
                item["catalogId"] = catalog_entry["id"]
                for key in ("hostAdapter", "launchQuery"):
                    item.pop(key, None)
                    if catalog_entry.get(key):
                        item[key] = catalog_entry[key]
            # An app that asks for nothing of Neyvia's gets an address of its own, where it has no part in the owner's
            # sign-in. Decided once, when it is added: no later version can widen it, and an app from before this
            # rule keeps working as it did.
            if previous:
                if previous.get("apart"):
                    item["apart"] = previous["apart"]
            elif item["kind"] == "app" and not _asks(item) and not item.get("hostAdapter"):
                item["apart"] = secrets.token_urlsafe(24)
            data["items"][item["id"]] = item
            data.get("removed", {}).pop(item["id"], None)
            atomic_write_json(self.index, data)
        return {"ok": True, "item": self._project(item)}

    @staticmethod
    def _starts(item, target, hashes, version, *, run):
        from .module_plugins import start_problem
        problem = start_problem(item["descriptor"], target, hashes, version, run=run)
        if problem:
            raise ValueError(f"{item['name']} can't start: {problem}. Nothing was changed. Correct the mod's files, then try again.")

    def update(self, identity, commit=None, preview=False, sha256=None):
        """Explicit update. A git source is never moved on its own: preview shows the commit it would
        move to and every file that changes; applying it needs that commit (and may pin its sha256)."""
        item = self._load()["items"].get(identity)
        if not item:
            raise ValueError("Source item is not installed")
        from .marketplace_catalog import reviewed_app
        reviewed = reviewed_app(item["catalogId"]) if item.get("catalogId") else None
        if reviewed and reviewed.get("unavailableReason"):
            raise ValueError(reviewed["unavailableReason"])
        git = str(item["source"]).startswith("https://")
        track = (item.get("pin") or {}).get("track") or "HEAD"
        source = reviewed["sourceUrl"] if reviewed else item["source"]
        ref = reviewed["sourceCommit"] if reviewed else track if git else item["ref"]
        if preview:
            return self._preview(item, source, ref)
        preview_path = self.store / "previews" / (identity + ".json")
        if not preview_path.is_file():
            raise ValueError("Preview the update first, then apply the files you reviewed")
        review = json.loads(preview_path.read_text(encoding="utf-8"))
        if (review["from"]["version"] != item["version"] or not sha256 or
                review["to"]["sha256"] != sha256 or review["to"]["commit"] != commit):
            raise ValueError("This update no longer matches the preview. Preview it again.")
        if git and not _HEX40.fullmatch(str(commit)):
            raise ValueError("Commit must be the full 40-character id from the preview")
        if reviewed and (commit != reviewed["sourceCommit"] or
                         (reviewed.get("sourceSha256") and sha256 != reviewed["sourceSha256"])):
            raise ValueError("The reviewed catalog changed. Preview the update again.")
        staging = self.store / "staging" / uuid.uuid4().hex
        staging.mkdir(parents=True)
        try:
            result = self._install(staging, source, commit if git else ref, item["id"], sha256,
                                   from_version=review["from"]["version"], catalog_entry=reviewed)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        with self._lock():
            data = self._load()
            if data["items"].get(identity, {}).get("pin"):
                data["items"][identity]["pin"]["track"] = track  # keep following the same branch, but only when asked
                atomic_write_json(self.index, data)
                result["item"] = self._project(data["items"][identity])
        return result

    def reinstall(self, identity):
        """Repair from the installed commit and tree hash, never today's upstream HEAD."""
        item = self._load()["items"].get(identity)
        if not item:
            raise ValueError("Source item is not installed")
        pin = item.get("pin") or {}
        expected = pin.get("treeSha256") or hashlib.sha256(json.dumps(sorted(item["sourceHashes"].items())).encode()).hexdigest()
        entry = {"id": item.get("catalogId", identity), **{key: item[key] for key in ("hostAdapter", "launchQuery") if item.get(key)}}
        staging = self.store / "staging" / uuid.uuid4().hex
        staging.mkdir(parents=True)
        try:
            return self._install(staging, item["source"], pin.get("commit") or item["ref"], identity, expected,
                                 from_version=item["version"], catalog_entry=entry if item.get("catalogId") else None,
                                 pin_track=pin.get("track"))
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _preview(self, item, source, ref):
        staging = self.store / "staging" / uuid.uuid4().hex
        staging.mkdir(parents=True)
        try:
            from .marketplace_catalog import reviewed_app
            reviewed = reviewed_app(item["catalogId"]) if item.get("catalogId") else None
            local, new, files, full, pin = self._stage(source, ref, staging, expected_id=item["id"],
                                                     sha256=reviewed.get("sourceSha256") if reviewed else None)
            changes = self.diff(item["sourceHashes"], files)
            same = full[:20] == item["version"]
            result = {"ok": True, "id": item["id"], "available": not same,
                    "from": {"version": item["version"], "commit": (item.get("pin") or {}).get("commit")},
                    "to": {"version": full[:20], "commit": (pin or {}).get("commit"), "sha256": full,
                           "archiveSha256": (pin or {}).get("archiveSha256")},
                    "diff": changes, "compat": new["compat"],
                    "apply": None if same else {"id": item["id"], **({"commit": pin["commit"]} if pin else {}), "sha256": full}}
            with self._lock():
                current = self._load()["items"].get(item["id"], {})
                if current.get("version") != item["version"]:
                    raise ValueError("This item changed while checking. Preview it again.")
                atomic_write_json(self.store / "previews" / (item["id"] + ".json"), result)
            return result
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _project(self, item, *, cached=False):
        from .marketplace_catalog import reviewed_app
        reviewed = reviewed_app(item["catalogId"]) if item.get("catalogId") else None
        try:
            valid = dict(_tree(Path(item["targetPath"]), cached=cached)) == item["sourceHashes"]
        except (ValueError, OSError):
            valid = False
        # Judged again on every read, so an app update that narrows the API range stops an old item cleanly.
        fit = compat.check(item.get("descriptor") or {})
        refused = fit["status"] == "incompatible"
        reason = "Its files changed. Reinstall to restore its checked copy." if not valid else fit["message"] if refused else None
        if item["kind"] == "app" and not reason and not _inside(Path(item["targetPath"]), item["entrypoint"]).is_file():
            reason = "Its screen is missing. Remove it, then install it again."
        return {**{key: value for key, value in item.items() if key not in {"sourceHashes", "descriptor", "apart"}},
                "access": "apart" if item.get("apart") else "everything", "accessText": access_text(item), "compat": fit, "summary": reviewed["summary"] if reviewed else item.get("summary", ""),
                "state": "integrity-blocked" if not valid else "incompatible" if refused else "active" if item["enabled"] else "disabled", "origin": "developer-source",
                "moduleId": item["id"], "permissions": [str(p) for p in (item.get("descriptor") or {}).get("permissions", [])][:12], "publisher": {"id": "local-owner", "name": "Local source"},
                "unavailableReason": reason, "canReinstall": not valid, "canOpen": item["kind"] == "app" and not reason and item["enabled"],
                "manifest": {"services": item.get("services", [])},
                "runtime": {"entrypoint": item["entrypoint"]}, "applicationProjection": {
                    "capabilities": [{"operationId": item["id"] + ".open", "name": item["name"]}],
                    "surfaces": [{"kind": "web"}] if item["kind"] == "app" else [], "compatibility": "neyvia-sdk.v1"}}

    def catalog(self, *, cached=False, kind=None):
        return {"ok": True, "items": [self._project(item, cached=cached) for item in self._load()["items"].values()
                                     if kind is None or item["kind"] == kind]}

    def _presentation_path(self, root, relative, *, bundled=False):
        # The index is data, not authority to read arbitrary local files. Only
        # the built-in call site can select the shipped-app boundary.
        boundary = EXAMPLES if bundled else self.store
        root = Path(os.path.abspath(root))
        target = Path(os.path.abspath(root / relative))
        root.relative_to(boundary)
        _inside(root, relative)
        target.resolve().relative_to(boundary)
        for path in (target, *target.parents):
            if path.is_symlink() or path.is_junction():
                raise ValueError("Store images cannot use links or junctions")
            if path == (EXAMPLES if bundled else self.root):
                break
        return target

    def _present(self, row, item, root=None, *, bundled=False):
        """Store presentation: icon, plain actions and source link. Read-only; never runs item code."""
        descriptor = item.get("descriptor") or {}
        root = Path(root or item["targetPath"])
        web_root = descriptor.get("webRoot", "www")
        manifest = {}
        try:
            path = self._presentation_path(root, web_root + "/manifest.webmanifest", bundled=bundled)
            if item["kind"] == "app" and path.is_file():
                manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RuntimeError):
            manifest = {}
        candidates = [descriptor["icon"]] if isinstance(descriptor.get("icon"), str) else []
        candidates += [web_root + "/" + icon["src"] for icon in manifest.get("icons", [])
                       if isinstance(icon, dict) and isinstance(icon.get("src"), str)]
        icon = None
        for relative in candidates:
            try:
                path = self._presentation_path(root, relative, bundled=bundled)
                kind = ICON_TYPES.get(path.suffix.lower())
                if kind and path.is_file() and path.stat().st_size <= ICON_LIMIT:
                    icon = "data:" + kind + ";base64," + base64.b64encode(path.read_bytes()).decode()
                    break
            except (ValueError, OSError, RuntimeError):
                continue
        source = str(item.get("source") or "")
        repository = source if source.startswith("https://") else descriptor.get("sourceRepository")
        actions = [{"name": action.get("name", ""), "description": action.get("description", ""), "mutability": action.get("mutability", "")}
                   for action in descriptor.get("actions", []) if isinstance(action, dict)]
        upstream = descriptor.get("upstream") if isinstance(descriptor.get("upstream"), dict) else None
        return {**row, "icon": icon, "summary": row.get("summary") or manifest.get("description", ""),
                "permissions": [str(p) for p in descriptor.get("permissions", [])][:12],
                "upstream": {k: str(upstream[k]) for k in ("repository", "license", "version") if k in upstream} if upstream else None,
                "sourceKind": "github" if source.startswith("https://") else "folder",
                "sourceRepository": repository if isinstance(repository, str) and repository.startswith("https://") else None,
                "actions": actions}

    def app_data(self, item, key, changes=None):
        """What an app that runs apart keeps for the account with this apart_key: its localStorage, since a browser gives
        such a page none. `changes` are [name, text] pairs, with null for a removed name; two windows of one app then
        never undo each other."""
        folder = self.store / "app-data" / (item["id"] + "-" + hashlib.sha256(key.encode()).hexdigest()[:16])
        path = folder / "storage.json"
        if changes is None:
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if not isinstance(changes, list) or any(not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str)
                                                or not isinstance(row[1], (str, type(None))) for row in changes):
            raise ValueError("App data is a list of names and texts")
        from .durability import atomic_write_text
        from .module_marketplace import _module_file_lock
        with _module_file_lock(folder):
            data = self.app_data(item, key)
            for name, text in changes:
                if text is None:
                    data.pop(name, None)
                else:
                    data[name] = text
            if sum(len(name) + len(text) for name, text in data.items()) > APP_DATA_LIMIT:
                raise ValueError("This app keeps more than 5 MB. Nothing was saved.")
            atomic_write_text(path, json.dumps(data))  # as plain ASCII: a browser's text may hold half a character
        return data

    def versions(self, item):
        folder = self.store / "items" / item["id"] / "versions"
        rows = []
        for path in folder.iterdir() if folder.is_dir() else []:
            if path.is_dir():
                rows.append({"version": path.name, "installedAt": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(path.stat().st_mtime)),
                             "current": path.name == item.get("version"), "previous": path.name == item.get("previousVersion")})
        return sorted(rows, key=lambda row: row["installedAt"], reverse=True)

    def updates(self):
        """Check upstream commits without downloading or changing any installed files."""
        from .marketplace_catalog import reviewed_app
        result = {}
        headers = None
        for identity, item in self._load()["items"].items():
            source = str(item.get("source") or "")
            try:
                if source.startswith("https://"):
                    reviewed = reviewed_app(item["catalogId"]) if item.get("catalogId") else None
                    if reviewed:
                        commit = reviewed.get("sourceCommit")
                    else:
                        match = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?", source)
                        if not match:
                            raise ValueError("The saved repository is invalid")
                        if headers is None:
                            headers = _github_headers()
                        commit = self._resolve_commit(match[1], match[2], (item.get("pin") or {}).get("track") or "HEAD", headers)
                    result[identity] = {"available": commit != (item.get("pin") or {}).get("commit"), "commit": commit}
                    continue
                files = _tree(Path(source).expanduser().resolve())
                version = hashlib.sha256(json.dumps(files).encode()).hexdigest()[:20]
                result[identity] = {"available": version != item["version"], "reason": "folder"}
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                result[identity] = {"available": None, "reason": "Couldn't check for updates: " + str(exc)}
        return {"ok": True, "updates": result}

    def remove(self, identity):
        with self._lock():
            data = self._load()
            item = data["items"].get(identity)
            if not item and identity in self.bundled_mods():
                raise ValueError("It is built into this build of Neyvia, so it can't be removed. Switch it off instead; it stays off.")
            if not item:
                raise ValueError("Source item is not installed")
            if item["enabled"]:
                raise ValueError("Turn it off before removing it")
            dependants = [row["id"] for row in data["items"].values() if identity in row.get("dependencies", [])]
            if dependants:
                raise ValueError("Needed by: " + ", ".join(dependants))
            folder = self.store / "items" / identity
            aside = None
            if folder.is_dir():
                # Recoverable: snapshots move aside instead of being deleted.
                aside = self.store / "removed" / (identity + "-" + uuid.uuid4().hex[:8])
                aside.parent.mkdir(parents=True, exist_ok=True)
                folder.rename(aside)
            del data["items"][identity]
            if aside:
                data.setdefault("removed", {})[identity] = {**item, "recoveryPath": str(aside)}
            if identity in self.bundled_mods():
                # Removing an override must not silently activate the bundled code.
                # Save the off choice with membership, so a failed save restores both.
                data["bundledDisabled"] = sorted(self.bundled_disabled(read_saved) | {identity})
            try:
                atomic_write_json(self.index, data)
            except BaseException:
                if aside:
                    aside.rename(folder)
                raise
        return {"ok": True, "removed": identity, "recoveryPath": str(aside) if aside else None,
                "item": {"id": identity, "name": item["name"], "kind": item["kind"], "state": "removed"}}

    def restore(self, identity):
        try:
            return self._restore(identity)
        except (OSError, KeyError, RuntimeError) as exc:
            raise ValueError("Neyvia couldn't finish restoring this copy. Refresh Apps and mods, then try again.") from exc

    def _restore(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", identity):
            raise ValueError("Choose a valid app or mod")
        with self._lock():
            data = self._load()
            if identity in data["items"]:
                raise ValueError("This item is already installed")
            from .module_marketplace import ModuleMarketplace
            if (ModuleMarketplace(self.root).module_root / identity).is_dir():
                raise ValueError("Source identity conflicts with an installed signed package")
            item = dict(data.get("removed", {}).get(identity) or {})
            if not item:
                raise ValueError("No saved removed copy is available")
            aside = Path(item["recoveryPath"]).resolve()
            if aside.parent != (self.store / "removed").resolve() or not aside.is_dir():
                raise ValueError("The saved removed copy is missing")
            try:
                saved = _inside(aside, "versions/" + item["version"])
            except ValueError as exc:
                raise ValueError("The saved removed copy is unavailable. Nothing was restored.") from exc
            if dict(_tree(saved)) != item["sourceHashes"]:
                raise ValueError("The saved removed files changed. Nothing was restored.")
            folder = self.store / "items" / identity
            if folder.exists():
                raise ValueError("An existing item folder prevents restoring this copy")
            item.pop("recoveryPath")
            item.update(enabled=False, targetPath=str(folder / "versions" / item["version"]))
            folder.parent.mkdir(parents=True, exist_ok=True)
            aside.rename(folder)
            data["items"][identity] = item
            del data["removed"][identity]
            try:
                atomic_write_json(self.index, data)
            except BaseException:
                folder.rename(aside)
                raise
        return {"ok": True, "item": self._present(self._project(item), item)}

    def _recovery_error(self, item):
        try:
            aside = Path(item["recoveryPath"]).resolve()
            if aside.parent != (self.store / "removed").resolve() or not aside.is_dir():
                return "The saved source copy is missing. Add it from source again."
            saved = _inside(aside, "versions/" + item["version"])
            if dict(_tree(saved, cached=True)) != item["sourceHashes"]:
                return "The saved source copy changed. Add it from source again."
        except (OSError, ValueError, KeyError, RuntimeError):
            return "The saved source copy is unavailable. Add it from source again."
        return ""

    def removed_rows(self, data):
        rows = []
        for identity, item in data.get("removed", {}).items():
            if identity in data["items"]:
                continue
            target = Path(item["recoveryPath"]) / "versions" / item["version"]
            error = self._recovery_error(item)
            row = {**{k: v for k, v in item.items() if k not in {"sourceHashes", "descriptor", "recoveryPath", "apart"}},
                   "state": "removed", "enabled": False, "canRestore": not error,
                   "hasRemovedCopy": True, "restoreUnavailableReason": error, "removedVersion": item["version"],
                   "canOpen": False, "canToggle": False, "canRemove": False,
                   "canUpdate": False, "canRollback": False, "origin": "developer-source"}
            rows.append(self._present(row, item, root=target))
        return rows

    def rollback(self, identity):
        """Go back to the version installed before the current one. Its saved copy is content addressed: it is
        re-hashed and must still match its version id. On/off is kept; the current version becomes the previous one,
        so rolling back again returns to it."""
        with self._lock():
            data = self._load()
            item = data["items"].get(identity)
            if not item:
                raise ValueError("Source item is not installed")
            previous = item.get("previousVersion")
            if not previous:
                raise ValueError(item["name"] + " has no earlier version to go back to")
            target = self.store / "items" / identity / "versions" / previous
            if not target.is_dir():
                raise ValueError("The earlier version's saved copy is missing, so it can't be used")
            files = _tree(target)
            digest = hashlib.sha256(json.dumps(files).encode()).hexdigest()
            if digest[:20] != previous:
                raise ValueError("The earlier version's saved copy changed on disk, so it can't be used")
            described = self._describe(target)
            if described["id"] != identity or described["kind"] != item["kind"]:
                raise ValueError("The earlier version is a different item")
            if described["compat"]["status"] != "compatible":
                raise ValueError(identity + ": " + described["compat"]["message"])
            if item.get("enabled"):
                on = self._enabled_map(data)
                missing = [dep for dep in described["dependencies"] if not on.get(dep)]
                if missing:
                    raise ValueError("The earlier version needs these on first: " + ", ".join(missing))
            current = item["version"]
            refs = dict(item.get("versionRefs", {}))
            refs.setdefault(current, item.get("ref"))
            item.update({key: described[key] for key in ("name", "summary", "manual", "contract", "contracts", "entrypoint",
                                                         "dependencies", "services", "descriptor", "compat")})
            item.update(version=previous, previousVersion=current, targetPath=str(target), sourceHashes=dict(files),
                        versionRefs=refs, rolledBackFrom=current)
            if refs.get(previous):
                item["ref"] = refs[previous]
                if item.get("pin") and _HEX40.fullmatch(str(refs[previous])):
                    restored_pin = dict(item.get("versionPins", {}).get(previous) or {})
                    item["pin"] = {**restored_pin, "track": item["pin"].get("track", "HEAD"),
                                   "commit": refs[previous], "treeSha256": digest}
            atomic_write_json(self.index, data)
        return {"ok": True, "item": self._project(item), "fromVersion": current, "toVersion": previous}

    def set_enabled(self, identity, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("Enabled must be boolean")
        with self._lock():
            data = self._load()
            if identity not in data["items"] and identity in self.bundled_mods():
                return {"ok": True, "item": self._set_bundled(data, identity, enabled)}
            if identity not in data["items"]:
                raise ValueError("Source item is not installed")
            item = data["items"][identity]
            state = self._project(item)
            if enabled and state["state"] == "integrity-blocked":
                raise ValueError("Installed source changed; update or reinstall it")
            if enabled and state["state"] == "incompatible":
                raise ValueError(state["compat"]["message"])
            dependencies = item["dependencies"]
            # A dependency may be another installed item or a mod built into this build.
            on = self._enabled_map(data)
            bundled = {row_id: row.get("dependencies", []) for row_id, (_, row) in self.bundled_mods().items() if row_id not in data["items"]}
            blocked = [dep for dep in dependencies if not on.get(dep)] if enabled else [
                row["id"] for row in data["items"].values() if identity in row["dependencies"] and row["enabled"]] + [
                row_id for row_id, deps in bundled.items() if identity in deps and on.get(row_id)]
            if blocked:
                raise ValueError("Active dependency: " + ", ".join(blocked))
            if enabled and item["kind"] == "mod" and not item["enabled"]:
                self._starts(item, Path(item["targetPath"]), item["sourceHashes"], item["version"], run=True)
            item["enabled"] = enabled
            atomic_write_json(self.index, data)
        return {"ok": True, "item": self._project(item)}

    def call(self, operation, args):
        if operation == "list":
            from .marketplace_catalog import available_rows
            catalog = self._load()
            data = catalog["items"]
            signed = self.signed_rows()
            signed_ids = {row["id"] for row in signed}
            removed = [row for row in self.removed_rows(catalog) if row["id"] not in signed_ids]
            recovery = {row["id"]: {key: row[key] for key in
                        ("canRestore", "hasRemovedCopy", "restoreUnavailableReason", "removedVersion")} for row in removed}
            # An active app's ready/Open state must come from its current bytes,
            # even if tampering preserved size and mtime. Inactive inventory and
            # mods can reuse hashes; launch/enable and dispatch still check strictly.
            items = [self._present(self._project(item, cached=not (item["kind"] == "app" and item["enabled"])), item)
                     for item in data.values()]
            reviewed = available_rows()
            # Built-in workspaces live in normal navigation, not a second pretend installer.
            # Installed source items, validated built-in mods and signed packages share this list.
            bundled = []
            for identity, (folder, manifest) in self.bundled_mods().items():
                if identity in data:
                    continue
                try:
                    described = self._describe(folder)
                    if described["compat"]["status"] != "compatible":
                        continue
                    bundled.append({**self._bundled_row(identity, item=described),
                                    **recovery.get(identity, {}),
                                    "canRemove": False, "canUpdate": False, "canRollback": False})
                except (OSError, ValueError):
                    continue
            # Recovery supplements a built-in or reviewed row; it never replaces
            # the switch or the current reviewed install pin with a tombstone.
            available = [{**row, **recovery.get(row["id"], {})} for row in reviewed if row["id"] not in data]
            visible_ids = {row["id"] for row in bundled + available}
            return {"ok": True, "items": items + bundled + signed + [row for row in removed if row["id"] not in visible_ids],
                    "available": available,
                    "publicAvailability": "No public apps are installable yet." if not any(row["state"] == "available" and not row.get("requiresGitHubAccess") for row in reviewed) else ""}
        if operation == "install":
            if args.get("catalogId"):
                return self.install_reviewed(args["catalogId"])
            if not isinstance(args.get("source"), str) or not args["source"].strip():
                raise ValueError("Choose a GitHub repository or a local folder to install")
            return self.install(args["source"], args.get("ref") or "HEAD", sha256=args.get("sha256"))
        if operation == "updates":
            return self.updates()
        if operation == "restore":
            return self.restore(args["id"])
        data = self._load()
        item = data["items"].get(args["id"])
        if not item:
            signed = next((row for row in self.signed_rows() if row["id"] == args["id"]), None)
            if signed:
                from .module_marketplace import ModuleMarketplace
                store = ModuleMarketplace(self.root)
                if operation == "get":
                    return {"ok": True, "item": signed}
                if operation == "set":
                    if args["enabled"]:
                        result = store.activate_installed_module(args["id"], requested_by="marketplace")
                        if result.get("activated") is not True:
                            # A refused activation is said with the host's reasons, never answered as a quiet Off.
                            blockers = [str(value) for value in [*(result.get("blockedBy") or []), *(result.get("securityEvidenceErrors") or [])] if value]
                            raise ValueError("Activation blocked: " + "; ".join(blockers) if blockers else "Activation did not complete")
                    else:
                        store.disable_module(args["id"], requested_by="marketplace", reason="Turned off in Apps and mods")
                    return self.call("get", args)
                if operation == "rollback":
                    result = store.rollback_module(args["id"], requested_by="marketplace", reason="Rolled back in Apps and mods")
                    return {**result, "item": self.call("get", args)["item"]}
                raise ValueError("This signed package does not support that action here")
        if not item and operation == "read" and re.fullmatch(r"[a-z][a-z0-9-]*", str(args["id"])):
            # An example not installed yet: its manual and contracts, read from this build, never run.
            folder = EXAMPLES / str(args["id"])
            example = self._describe(folder) if folder.is_dir() and folder.parent == EXAMPLES else None
            if example and example["id"] == args["id"]:
                return {"ok": True, "id": example["id"], "manual": _inside(folder, example["manual"]).read_text(encoding="utf-8"),
                        "contracts": json.loads(_inside(folder, example["contract"]).read_text(encoding="utf-8")), "versions": []}
        if operation == "set":
            return self.set_enabled(args["id"], args["enabled"])
        if not item and operation in {"get", "remove"} and args["id"] in self.bundled_mods():
            if operation == "get":
                return {"ok": True, "item": self._bundled_row(args["id"])}
            return self.remove(args["id"])
        if not item:
            raise ValueError("Source item is not installed")
        if operation == "rollback":
            return self.rollback(args["id"])
        if operation == "set":
            return self.set_enabled(args["id"], args["enabled"])
        if operation == "get":
            return {"ok": True, "item": self._present(self._project(item), item)}
        if operation == "remove":
            return self.remove(args["id"])
        if operation == "update":
            return self.update(args["id"], commit=args.get("commit"), preview=bool(args.get("preview")), sha256=args.get("sha256"))
        if operation == "reinstall":
            return self.reinstall(args["id"])
        if operation == "read":
            target = Path(item["targetPath"])
            return {"ok": True, "id": item["id"], "manual": _inside(target, item["manual"]).read_text(encoding="utf-8"),
                    "contracts": json.loads(_inside(target, item["contract"]).read_text(encoding="utf-8")),
                    "versions": self.versions(item)}
        raise ValueError("Unknown source marketplace operation")

    def install_reviewed(self, identity):
        from .marketplace_catalog import reviewed_app
        app = reviewed_app(identity)
        if not app:
            raise ValueError("This app is not in the reviewed catalog")
        if app.get("unavailableReason"):
            raise ValueError(app["unavailableReason"])
        return self.install(app["sourceUrl"], app["sourceCommit"], expected_id=identity,
                            sha256=app.get("sourceSha256"), catalog_entry=app)

    def signed_rows(self):
        from .module_marketplace import ModuleMarketplace
        rows = []
        catalog = ModuleMarketplace(self.root).installed_catalog(include_source=False)
        if catalog.get("schema") != "neyvia.installed-module-catalog/v1":
            raise ValueError("The signed package catalog format isn't supported")
        for item in catalog["modules"]:
            if item.get("origin") == "developer-source":
                continue
            runtime = item.get("runtime") or {}
            app = str(runtime.get("entrypoint", "")).endswith((".html", ".htm"))
            rows.append({**item, "id": item["moduleId"], "kind": "app" if app else "mod", "origin": "signed",
                         "canOpen": app and item["state"] == "active", "source": item.get("sourceUrl", ""),
                         "canRemove": False, "canUpdate": False, "canRollback": bool(item.get("actions", {}).get("rollback")),
                         "canToggle": bool(item.get("actions", {}).get("activate") or item.get("actions", {}).get("disable")),
                         "unavailableReason": "; ".join(item.get("securityErrors", [])) or item.get("integrityError") or None})
        return rows


def handle_command(backend, command, args):
    if command not in COMMANDS:
        raise ValueError("Unknown source marketplace command")
    return SourceMarketplace(backend.root).call(command[len("source_marketplace_"):-len("_command")], args)


def authorize_app(backend, handler):
    identity = handler.headers.get("X-Neyvia-App")
    if identity:
        row = next((item for item in SourceMarketplace(backend.root).catalog()["items"] if item["id"] == identity), None)
        if not row or row["kind"] != "app" or row["state"] != "active":
            raise ValueError("This marketplace app is disabled or unavailable")


def serve_sdk(backend, handler):
    # Use the same owner session boundary as hosted application assets.
    if not backend.authenticated_session(handler):
        from .web_backend import _json_response  # it says how long it is: without that the page waits until it gives up
        _json_response(handler, 401, {"ok": False, "loginRequired": True})
        return
    path = Path(__file__).resolve().parents[2] / "packages/neyvia-sdk/index.js"
    body = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "text/javascript; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "private, no-cache")
    handler.end_headers()
    handler.wfile.write(body)
