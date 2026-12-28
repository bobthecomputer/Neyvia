"""Generate a navigable module map from source ownership, imports and CL manuals.

What each file contributes (describe) is kept by its content in module_facts, so a run reads only changed files and
puts the map together from the kept facts. ``generate(fresh=True)`` reads everything; both give the same bytes.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
import sys
from collections import defaultdict
from pathlib import Path, PurePosixPath

from .module_facts import Reader
from .module_plugins import REPO, manifests

SCOPES = {"src/grant_agent": "backend", "web/src/neyvia/next": "surface",
          "web/src/neyvia": "surface",
          "apps": "app", "manuals/cl": "manual", "manuals/skills": "skill", "tools": "tool",
          "connectors": "connector", "plugins/neyvia-core": "pack-core", "plugins/neyvia-opencode": "opencode-plugin", "plugins/neyvia": "plugin", "scripts/gamedev": "gamedev",
          "src/neyvia_sdk": "sdk-python", "packages/neyvia-sdk": "sdk-js",
          "web/src": "web", "scripts": "script", "config": "configuration",
          "desktop-ui": "desktop", "src-tauri": "desktop-native", "rust": "rust",
          "templates": "template"}
EXCLUDED = {"__pycache__", "node_modules", ".git", ".agent_control", ".neyvia", ".build", "dist", "target", "build"}
REGISTRY = REPO / "config/neyvia.modules.json"
GENERATOR_SOURCES = ('src/grant_agent/module_map.py', 'scripts/generate_module_map.py')
CONFIGURATION_INPUTS = ('config/contract_path_policy.json', 'config/neyvia_manuals.json')
OWNERS_OWN = "working-with-paul"  # a manual about one person: only their PC has it, so the shipped Neyvia manual does not lead to it
SOURCE_SUFFIXES = frozenset({
    '.py', '.pyw', '.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.css', '.scss', '.sass',
    '.html', '.vue', '.svelte', '.rs', '.cl', '.gd', '.go', '.java', '.cs', '.c', '.cc',
    '.cpp', '.h', '.hpp', '.sh', '.ps1', '.sql',
})
PRIVATE_SOURCE_PATHS = frozenset({"config/neyvia_secret_broker.json"})


def private_source(path):
    """Private runtime configuration is never a browsable module source."""
    name = Path(path)
    if name.is_absolute():
        try:
            name = name.resolve().relative_to(REPO.resolve())
        except ValueError:
            return False
    return name.as_posix().casefold() in PRIVATE_SOURCE_PATHS


def is_source_file(path):
    """Only executable/implementation sources participate in source currency."""
    return Path(path).suffix.lower() in SOURCE_SUFFIXES


def _guard_read(path):
    # The guard inspects only resolved path/name metadata before any bytes are read.
    from .proof_credential_guard import check_access
    check_access(path)


def _normalized_digest(path):
    raw = path.read_bytes()
    try:
        raw = raw.decode("utf-8").replace("\r\n", "\n").encode("utf-8")
    except UnicodeDecodeError:
        pass
    return hashlib.sha256(raw).hexdigest()


def source_digest(path):
    path = Path(path)
    if not is_source_file(path):
        raise ValueError("Module source currency accepts source files only")
    _guard_read(path)
    return _normalized_digest(path)


def source_hashes(files, *, repo=REPO):
    """Hash only source files; ownership-only/configuration rows carry no source digest."""
    result = {}
    for file in files:
        path = Path(file)
        if not path.is_absolute():
            path = Path(repo) / path
        if is_source_file(path):
            result[str(file).replace("\\", "/")] = source_digest(path)
    return result


def configuration_hashes():
    """Keep explicit public generator-policy bindings separate from source currency."""
    result = {}
    for file in CONFIGURATION_INPUTS:
        path = REPO / file
        _guard_read(path)
        result[file] = _normalized_digest(path)
    return result


def _release_tracked():
    """A frozen release has no git; Apply writes the source tree's tracked list beside it (neyvia_apply)."""
    listed = REPO / ".git-tracked-files"
    try:
        names = {name for name in listed.read_bytes().decode("utf-8", "surrogateescape").split("\0") if name}
    except OSError:
        return None
    return names or None


def _tracked_files():
    """Files git tracks in this tree, or None when the tree is not its own git checkout (a frozen release).

    Untracked files (a scratch script, a half-written module) are not part of the committed map, so they must not
    make it drift: 1 Nov the live self-check stayed red on files nobody had committed. Off: NEYVIA_MODULE_MAP_TRACKED=0.
    """
    if os.environ.get("NEYVIA_MODULE_MAP_TRACKED", "1") == "0":
        return None
    import subprocess
    from .git_look import run
    try:
        top = run(REPO, "rev-parse", "--show-toplevel", text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=60)
        if top.returncode or Path(top.stdout.strip()).resolve() != REPO.resolve():
            return _release_tracked()
        listed = run(REPO, "ls-files", "-z", "--cached", capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return _release_tracked()
    if listed.returncode:
        return None
    return {name for name in listed.stdout.decode("utf-8", "surrogateescape").split("\0") if name}


# What a release leaves out by design (the packaging contract in neyvia_apply.build_service: BACKEND_PARTS, scripts,
# web/src): the desktop window's source and the generated index beside the source. Every other scope is required in
# a release; contract modulemap.release-parts keeps this list and the packaging disjoint and complete.
RELEASE_OMITS = frozenset({"src-tauri", "rust", "desktop-ui", "connectors", "MODULES.md"})


def _own_checkout():
    """True when this tree is the top of its own git checkout. A release sits inside the source tree's ignored
    .agent_control folder, so git there answers for the parent checkout, not for the release."""
    import subprocess
    from .git_look import run
    try:
        top = run(REPO, "rev-parse", "--show-toplevel", capture_output=True, timeout=60, text=True, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return not top.returncode and Path(top.stdout.strip()).resolve() == REPO.resolve()


def _release_manifest():
    """The release.json beside this tree when the tree is a frozen release (releases/<stamp>/backend, not a git checkout).

    Since 7 Nov a release carries .git-tracked-files, so _tracked_files() is a set there too; asking it whether the
    tree is a release made every release self-check read the parts it omits (src-tauri, rust) as drift (16 Nov,
    release 20261115-233900). Ask git directly instead.
    """
    path = REPO.parent / "release.json"
    if REPO.name != "backend" or not path.is_file() or _own_checkout():
        return None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return manifest if isinstance(manifest, dict) and manifest.get("stamp") == REPO.parent.name else None


def _parts_not_carried():
    """The packaging omissions (RELEASE_OMITS) absent from this tree, when it is a validated frozen release.

    A release carries only the service parts, so the full map always "drifted" there and every release self-check
    that reached the map read red (2 Nov, scratch 48418, release 20261102-031602). Only the listed omissions are
    excused: a release missing any other scope (src/grant_agent, web/src, ...) or one carried file still drifts, and
    a source checkout excuses nothing. Off: NEYVIA_MODULE_MAP_RELEASE_PARTS=0.
    """
    if os.environ.get("NEYVIA_MODULE_MAP_RELEASE_PARTS", "1") == "0" or _release_manifest() is None:
        return frozenset()
    return frozenset(part for part in RELEASE_OMITS if not (REPO / part).exists())


def _carried(actual, absent):
    """The map limited to the parts this tree carries: owned files and their hashes outside the absent scope folders,
    and no module whose files all sit there (what generate() makes from a release's own files)."""
    if not absent:
        return actual
    keep = lambda file: not any(file.startswith(scope + "/") for scope in absent)  # noqa: E731
    return {**actual, "ownedFiles": [file for file in actual.get("ownedFiles") or [] if keep(file)],
            "sourceHashes": {file: digest for file, digest in (actual.get("sourceHashes") or {}).items() if keep(file)},
            "modules": [{**row, "files": [file for file in row["files"] if keep(file)]} for row in actual.get("modules") or []
                        if not row["files"] or any(keep(file) for file in row["files"])]}


def keep_omitted(result, before):
    """A map made inside a release, with the parts a release leaves out (the desktop window, rust) as the map before
    had them, so shipping a change there does not drop their modules."""
    absent = _parts_not_carried()
    carried = _carried(before, absent)
    here = {row["id"] for row in result["modules"]} | {row["id"] for row in carried.get("modules") or []}
    rows = [row for row in before.get("modules") or [] if row["id"] not in here]
    known = here | {row["id"] for row in rows}
    elsewhere = set(before.get("ownedFiles") or []) - set(carried.get("ownedFiles") or [])
    return {**result, "ownedFiles": sorted({*result["ownedFiles"], *elsewhere}),
            "sourceHashes": dict(sorted({**{name: digest for name, digest in (before.get("sourceHashes") or {}).items() if name in elsewhere},
                                         **result["sourceHashes"]}.items())),
            "modules": sorted([*result["modules"], *({**row, "dependencies": [name for name in row["dependencies"] if name in known]} for row in rows)],
                              key=lambda row: row["id"])}


def _owned_drift(actual, files, hashes, absent):
    """True when the tree's owned files or their hashes differ from the map, after the excused omissions only."""
    carried = _carried(actual, absent)
    return carried.get("ownedFiles") != files or carried.get("sourceHashes") != hashes


def _walked(policy):
    """Files below the scopes of a tree that has no list of tracked files."""
    files = set()
    for scope in SCOPES:
        for directory, children, names in (REPO / scope).walk():
            children[:] = [name for name in children if name not in EXCLUDED and not name.endswith(('.egg-info', '.dist-info'))
                           and not (directory / name).is_junction()
                           and not any(((directory / name).relative_to(REPO).as_posix() + '/').startswith(prefix)
                                       for prefix in policy['noBehaviourPrefixes'])]
            files.update((directory / name).relative_to(REPO).as_posix() for name in names)
    return files


def _in_scope(name, policy, folders):
    """Whether a tracked file sits below a scope with no excluded folder between them."""
    for scope in SCOPES:
        if not name.startswith(scope + "/"):
            continue
        inside = scope
        for part in name[len(scope) + 1:].split("/")[:-1]:
            inside += "/" + part
            if inside not in folders:
                folders[inside] = not (part in EXCLUDED or part.endswith(('.egg-info', '.dist-info'))
                                       or any((inside + "/").startswith(prefix) for prefix in policy['noBehaviourPrefixes']))
            if not folders[inside]:
                break
        else:
            return True
    return False


def inventory(reader=None):
    """The files the map covers, sorted; listed once per reader."""
    reader = reader or _reader()
    if reader.listed is not None:
        return reader.listed
    from .contract_coverage import classify
    policy_path = REPO / 'config/contract_path_policy.json'
    _guard_read(policy_path)
    policy = json.loads(policy_path.read_text(encoding='utf-8'))
    tracked = _tracked_files()
    folders = {}
    names = _walked(policy) if tracked is None else (name for name in tracked if _in_scope(name, policy, folders))
    names = [name for name in names if not name.endswith(('.pyc', '.pyo')) and not private_source(name)
             and classify(name, policy)['kind'] in {'behaviour', 'unknown'}]
    reader.listed = sorted(reader.look(names))
    return reader.listed


def file_identity(path):
    scope = next(scope for scope in SCOPES if path.startswith(scope + "/"))
    return SCOPES[scope] + "." + str(Path(path[len(scope) + 1:]).with_suffix("")).replace("\\", "/").replace("/", ".")


_COMMENT_NOISE = re.compile(r"^(?:!|@ts-|eslint|prettier|jshint|global |use strict|-\*-|coding[:=]|type: ?ignore|noqa|pylint|"
                            r"SPDX|Copyright|\(c\)|license|#region|#endregion|requires -|[-=*#/_~]{3,}$)", re.IGNORECASE)


def _first_sentence(lines):
    """The first paragraph of a comment, joined, cut at its first sentence and at 240 characters."""
    paragraph = []
    for line in lines:
        text = line.strip()
        if not text:
            if paragraph:
                break
            continue
        if not paragraph and _COMMENT_NOISE.match(text):
            continue
        paragraph.append(text)
    text = " ".join(paragraph).strip()
    match = re.match(r"(.+?[.!?])(?:\s|$)", text)
    text = (match.group(1) if match else text).strip()
    return text[:240] if len(text) >= 12 else None


def lead_comment(path, source):
    """What a non-Python source file says it is: its leading comment, HTML title or CL manual title. None if silent."""
    suffix = Path(path).suffix.lower()
    text = source.lstrip("\ufeff")
    if suffix == ".cl":
        match = re.match(r"(?:CL \d[^\n]*\n)?L [\w.-]+ v\d+ -- ([^\n]+)", text)
        return match.group(1).strip()[:240] if match and "Authored executable manual" not in match.group(1) else None
    if suffix in {".html", ".vue", ".svelte"}:
        match = re.search(r"<title>([^<]{3,})</title>", text, re.IGNORECASE) or re.match(r"\s*<!--(.*?)-->", text, re.DOTALL)
        return _first_sentence(match.group(1).splitlines()) if match else None
    lines = text.splitlines()
    while lines and (not lines[0].strip() or lines[0].startswith("#!")):
        lines.pop(0)
    if suffix in {".sh", ".ps1", ".gd", ".py", ".pyw"}:
        if suffix == ".ps1" and lines and lines[0].strip().startswith("<#"):
            body = []
            for line in lines:
                body.append(line.strip().removeprefix("<#").removesuffix("#>").strip())
                if "#>" in line:
                    break
            return _first_sentence([line for line in body if not line.startswith(".")])
        comment = []
        for line in lines:
            if not line.startswith("#"):
                break
            comment.append(line.lstrip("#"))
        return _first_sentence(comment)
    if suffix == ".sql":
        comment = []
        for line in lines:
            if not line.startswith("--"):
                break
            comment.append(line[2:])
        return _first_sentence(comment)
    # C-family, JavaScript, CSS: a leading /* */ block or // lines (imports may come first in a module).
    body = "\n".join(lines)
    match = re.match(r"\s*(?:(?:import|export)\b[^\n]*\n\s*)*/\*+(.*?)\*/", body, re.DOTALL)
    if match:
        return _first_sentence(line.strip().lstrip("*").strip() for line in match.group(1).splitlines())
    comment = []
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("//"):
            if comment or not stripped.startswith(("import ", "export ", "'use ", '"use ')):
                if comment:
                    break
                if stripped:
                    break
            continue
        comment.append(stripped.lstrip("/!").strip())
    said = _first_sentence(comment)
    if not said:
        # No leading comment: the first doc comment near the top (usually on the main export).
        match = re.search(r"/\*\*(.*?)\*/", "\n".join(lines[:120]), re.DOTALL)
        said = _first_sentence(line.strip().lstrip("*").strip() for line in match.group(1).splitlines()) if match else None
    return said


def data_description(path, text):
    """What a JSON or TOML data file says it is: a description-like field, or what a contract manifest covers."""
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".toml":
        match = re.search(r'^description\s*=\s*"([^"]{8,})"', text, re.MULTILINE)
        return match.group(1)[:240] if match else _first_sentence(line.lstrip("#") for line in text.splitlines() if line.startswith("#"))
    if suffix != ".json":
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    for key in ("description", "$comment", "purpose", "summary", "claim", "title"):
        if isinstance(value.get(key), str) and len(value[key].strip()) >= 8:
            return _first_sentence(value[key].splitlines()) or value[key].strip()[:240]
    if isinstance(value.get("area"), str) and isinstance(value.get("contracts"), list):
        return "Contracts for the " + value["area"] + " area (" + str(len(value["contracts"])) + "), each a claim with the code that checks it."
    if isinstance(value.get("schema"), str):
        return "Data in the " + value["schema"] + " format."
    return None


def describe(file, text):
    """What one file contributes to the map, from its name and text alone (module_facts keeps it by content)."""
    path = PurePosixPath(file)
    suffix = path.suffix
    if not is_source_file(file):
        return {"said": data_description(file, text) if len(text) <= 2_000_000 else None}
    facts = {"said": None, "api": [], "imports": [], "events": re.findall(r'(?:bus\.emit|\.publish)\([\'\"]([^\'\"]+)', text),
             "settings": re.findall(r'(?:prefs|settings)\.([A-Za-z_]\w*)', text)}
    if suffix != ".py":
        # Paths as written; the map completes their endings against the files there are.
        facts["imports"] = [posixpath.normpath(posixpath.join(posixpath.dirname(file), match[1]))
                            for match in re.finditer(r'(?:from\s*|import\s*\()[\'\"](\.[^\'\"]+)', text)]
        facts["api"] = re.findall(r'export\s+(?:const|function|class)\s+(\w+)', text)
        facts["said"] = lead_comment(file, text)
        return facts
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {"said": None, "api": [], "imports": [], "events": [], "settings": [], "broken": True}
    defined = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    doc = ast.get_docstring(tree)
    if not (doc and doc.strip()):
        # No module docstring: the first top-level function or class docstring says what the file is for.
        doc = next((ast.get_docstring(node) for node in defined if ast.get_docstring(node)), None)
    facts["said"] = doc.splitlines()[0].strip()[:240] if doc and doc.strip() else lead_comment(file, text)
    facts["api"] = [node.name for node in defined if not node.name.startswith("_")]
    imports, named = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Tuple) and len(node.elts) == 4 and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str):
            named.add(node.elts[0].value)
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = path.parent
                for _ in range(node.level - 1):
                    base = base.parent
            elif (node.module or "").startswith("grant_agent"):
                base = PurePosixPath("src")
            else:
                continue
            target = base / (node.module or "").replace(".", "/")
            imports.update([target.as_posix() + ".py", (target / "__init__.py").as_posix()])
    facts["imports"], facts["tuples"] = sorted(imports), sorted(named)
    if file.startswith("src/grant_agent/"):
        from .contract_coverage import package_of, symbols
        facts["symbols"] = symbols(tree, package_of(file)[1])
    return facts


def _reader(fresh=False):
    """Reads each file once, from memory or the kept facts when its bytes are known."""
    import hashlib
    code = hashlib.sha256(b"".join((REPO / name).read_bytes() for name in (
        "src/grant_agent/module_map.py", "src/grant_agent/module_facts.py", "src/grant_agent/contract_coverage.py"))).hexdigest()
    return Reader(REPO, describe, code, guard=_guard_read, fresh=fresh)


def tool_names(reader, files, catalog_root=None):
    """The name of every native tool.

    Loading the tool registry is most of a short run. Its names are kept with the files it loaded: while those, the
    configuration and the set of Python files stay the same, so do the names."""
    root = Path(catalog_root).resolve() if catalog_root is not None else REPO / ".agent_control/mod/catalog"
    data = [name for name in files if name.startswith(("apps/", "config/", "plugins/")) and name.endswith((".json", ".toml")) and not private_source(name)]
    python = [name for name in files if name.startswith("src/grant_agent/") and name.endswith(".py")]
    switches = sorted(f"{name}={value}" for name, value in os.environ.items() if name.startswith(("NEYVIA_", "FLUXIO_"))
                      and value.strip().lower() in {"0", "1", "on", "off", "true", "false"})

    def key(loaded):
        reader.read([*loaded, *data], facts=False)
        return "tools|" + hashlib.sha256(json.dumps([switches, python, [[name, reader.digest(name)] for name in [*loaded, *data]]]).encode()).hexdigest()

    loaded = reader.kept("tool-files")
    if loaded and not (root / ".agent_control").exists() and (names := reader.kept(key(loaded))):
        return names
    from .native_tools import NativeToolRegistry
    names = list(NativeToolRegistry(root)._specs)
    source = str(REPO / "src") + os.sep
    loaded = sorted({Path(path).relative_to(REPO).as_posix() for module in list(sys.modules.values())
                     if (path := getattr(module, "__file__", None)) and path.startswith(source)})
    if "src/grant_agent/native_tools.py" in loaded:
        reader.keep("tool-files", loaded)
        reader.keep(key(loaded), names)
    return names


REFERENCE = re.compile(r'(?:src/grant_agent|web/src/neyvia|apps|manuals/cl|scripts/gamedev|plugins/neyvia|tools|connectors|src/neyvia_sdk|packages/neyvia-sdk)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+')
CONNECTORS = ("unity", "godot", "blender", "android", "roblox")


def _manual_facts(row):
    from .neyvia_manuals import document
    try:
        manual = document(row)[1]
    except ValueError as exc:
        raise ValueError(f"{row['id']}: {exc}") from exc
    actions = [action for chapter in manual["chapters"].values() for action in chapter["actions"].values()]
    return {"references": sorted({match.rstrip(".") for match in REFERENCE.findall(json.dumps(manual, ensure_ascii=False))}),
            "tools": sorted({action["tool"] for action in actions}),
            "contracts": [[contract["id"], contract.get("checkedAt", []) + contract.get("impact", [])]
                          for contract in manual.get("proofs", {}).get("contracts", [])],
            "links": " ".join(manual["chapters"].get("module-manuals", {}).get("guidance", [])) if row["id"] == "neyvia" else "",
            "connectors": {name: sorted({action["tool"] for action in actions if name in json.dumps(action).lower()})
                           for name in CONNECTORS} if row["id"] == "game-dev" else {}}


def manual_facts(reader):
    """[(index row, what the map takes from that manual)] in index order."""
    index = json.loads((REPO / "config/neyvia_manuals.json").read_text(encoding="utf-8"))["manuals"]
    cache = json.loads((REPO / "config/fixcl_manual_cache.json").read_text(encoding="utf-8"))
    compiler = "".join(str(reader.digest(name)) for name in sorted({*cache.get("compiler", {}), "src/grant_agent/neyvia_manuals.py",
                                                                    "src/grant_agent/manual_contracts.py"}))
    reader.read([row[key] for row in index for key in ("clSource", "path") if row.get(key)], facts=False)
    result = []
    for row in index:
        parts = [row["id"], compiler, str(reader.digest(row.get("clSource", row["path"]))), str(reader.digest(row["path"]))]
        key = "manual|" + hashlib.sha256("|".join(parts).encode()).hexdigest()
        result.append((row, reader.kept(key) or reader.keep(key, _manual_facts(row))))
    return result


def generate(catalog_root=None, *, reader=None, fresh=False):
    """The whole map. ``fresh`` reads every file again instead of using what earlier runs kept."""
    reader = reader or _reader(fresh)
    files = inventory(reader)
    guarded = []  # a data file whose name looks like saved credentials is owned but never opened
    for file in files:
        if not is_source_file(file) and PurePosixPath(file).suffix.lower() in {".json", ".toml"}:
            try:
                _guard_read(REPO / file)
            except PermissionError:
                guarded.append(file)
    described = [file for file in files if (is_source_file(file) or PurePosixPath(file).suffix.lower() in {".json", ".toml"}) and file not in guarded]
    reader.read(described)
    described = set(described)
    plugins = manifests()
    ownership = {file: row["id"] for row in plugins for file in row["files"]}
    if len(ownership) != sum(len(row["files"]) for row in plugins):
        raise ValueError("Two optional modules own the same file")
    modules = {}
    imports = defaultdict(set)
    catalog = set(tool_names(reader, files, catalog_root))
    manual_tools = defaultdict(set)
    _guard_read(REPO / 'config/neyvia_manuals.json')
    manuals = manual_facts(reader)
    references = defaultdict(set)
    for row, facts in manuals:
        for name in facts["references"]:
            references[name].add(row["id"])
    descriptions = {row["id"]: str(row.get("description") or "").strip().rstrip(".") for row, _ in manuals}
    links = next(facts["links"] for row, facts in manuals if row["id"] == "neyvia")
    unlinked = [row["id"] for row, _ in manuals if row["id"] != OWNERS_OWN and "id='" + row["id"] + "'" not in links]
    if unlinked:
        raise ValueError("The Neyvia manual (manuals/cl/neyvia.cl, chapter module-manuals) has no line that leads to: " + ", ".join(unlinked))
    missing = []
    for row, facts in manuals:
        for name in facts["tools"]:
            manual_tools[name].add(row["id"])
            if name not in catalog:
                missing.append(row["id"] + ": " + name)
    if missing:
        raise ValueError("Manual names missing action(s): " + ", ".join(sorted(set(missing))))
    # An import can be written in another case than the file has; Windows opens it all the same.
    spelled = {file.casefold(): file for file in files}
    folders = {folder.casefold(): folder for file in files for folder in map(str, PurePosixPath(file).parents)}
    for file in files:
        identity = ownership.get(file, file_identity(file))
        row = modules.setdefault(identity, {"id": identity, "name": identity.split(".")[-1],
            # Filled from the file's own words (docstring, leading comment) or, failing that, its manual.
            "purpose": None,
            "files": [], "manual": "neyvia", "manuals": [], "actions": [], "settings": [],
            "events": [], "dependencies": [], "ownerSurface": None,
            "optional": False, "publicApi": [], "contracts": ["modules.verify-map"]})
        row["files"].append(file)
        if file.startswith(("src/neyvia_sdk/", "packages/neyvia-sdk/")):
            row["manual"] = "modules"
            row["ownerSurface"] = "App / mod SDK"
        path = PurePosixPath(file)
        facts = reader.facts(file) if file in described else {"said": None}
        said = facts["said"]
        if not is_source_file(file):
            row["purpose"] = row["purpose"] or said
            continue
        if path.suffix == ".py":
            if facts.get("broken"):
                continue
            row["purpose"] = row["purpose"] or said
            for name in facts["tuples"]:
                exact = name if name in catalog else "neyvia." + name
                if exact in catalog:
                    row["actions"].append(exact)
            imports[file].update(facts["imports"])
        else:
            for target in facts["imports"]:
                parent, _, name = target.rpartition("/")
                name = spelled.get(target.casefold()) or folders.get(parent.casefold(), parent) + "/" + name
                imports[file].update([name, *(name + extension for extension in (".js", ".jsx", ".ts", ".tsx"))])
            exported = facts["api"]
            if exported and file.startswith("web/"):
                row["ownerSurface"] = "Neyvia / " + row["name"]
            if path.suffix == ".cl" and file.startswith("manuals/cl/"):
                row["manual"] = path.stem
                said = None  # filled below from the manual index's own description
            if said and not row["purpose"]:
                row["purpose"] = said
            elif exported and file.startswith("web/") and not row["purpose"]:
                # No comment says what it is: say so, and name what it exports rather than inventing a purpose.
                row["purpose"] = ("No description in the file yet; it exports " + ", ".join(exported[:4])
                                  + (" (interface controls)." if path.suffix == ".jsx" else " (interface state and behavior)."))
            if path.suffix == ".css" and not row["purpose"]:
                row["purpose"] = "Styles " + path.stem + " with Neyvia's shared theme tokens."
            if file.startswith("apps/scroll-study/"):
                row["manual"] = "scroll-generator"
                row["ownerSurface"] = "Scroll Study"
            if file.startswith("scripts/gamedev/"):
                row["manual"] = "game-dev"
                row["ownerSurface"] = "Game development"
        row["publicApi"] += facts["api"]
        row["events"] += facts["events"]
        row["settings"] += facts["settings"]
    for plugin in plugins:
        row = modules[plugin["id"]]
        row.update({key: plugin[key] for key in ("name", "purpose", "manual", "settings", "events", "dependencies", "ownerSurface", "optional")})
        row["actions"] = [action["name"] for action in plugin["actions"]]
        row["contracts"].append(plugin["manual"] + ".verify-greeting")
    file_owners = {file: identity for identity, row in modules.items() for file in row["files"]}
    from .contract_gate import sites, python_sites
    from .contract_coverage import SymbolOwners
    python_owners=python_sites(files)
    symbols=SymbolOwners(REPO,files,known=lambda file: reader.facts(file).get("symbols"))
    # Every Python file there is, tracked or not: a contract can name one that the map does not own.
    present={path.relative_to(REPO).as_posix() for path in (REPO/'src/grant_agent').rglob('*.py')}
    bound={}
    def owners_of(reference, *, through_symbols=False):
        key=(reference,through_symbols)
        if key not in bound:
            found=sites(reference,python_owners=python_owners,source_paths=present)
            bound[key]=sorted({file_owners[file] for file in (found | symbols.sites(reference) if through_symbols else found) if file in file_owners})
        return bound[key]
    for row in modules.values():row['outcomeContracts']=[]
    for _,facts in manuals:
        for identity,checked_at in facts['contracts']:
            if identity=='modules.verify-map':continue
            for reference in checked_at:
                for owner in owners_of(reference,through_symbols=True):modules[owner]['outcomeContracts'].append(identity)
    # An adapter's own source owns its executable witnesses. This does not
    # propagate to its imports or to arbitrary sourceFiles lists.
    declared={identity for _,facts in manuals for identity,_ in facts['contracts'] if identity!='modules.verify-map'}
    for path in (REPO/'config/proofs').glob('*.json'):
        manifest=json.loads(path.read_text(encoding='utf-8'))
        if not manifest.get('area'):continue
        outcomes=[row['id'] for row in manifest.get('contracts',[]) if row['id'] in declared]
        for owner in {*owners_of(manifest.get('runner','')),*owners_of(manifest.get('module',''))}:
            modules[owner]['outcomeContracts'].extend(outcomes)
    action_owners = defaultdict(set)
    for identity, row in modules.items():
        for name in row["actions"]:
            action_owners[name].add(identity)
    # The generic registry owns dynamically constructed definitions that cannot
    # be attributed to a literal tuple. Mark provenance instead of guessing.
    registry_owner = modules["backend.native_tools"]
    registry_owner["actions"] += [name for name in catalog if not action_owners[name]]
    written = {path.stem for path in (REPO / "manuals/cl").glob("*.cl")}
    for identity, row in modules.items():
        deps = set(row["dependencies"])
        for file in row["files"]:
            deps.update(file_owners[target] for target in imports[file] if target in file_owners and file_owners[target] != identity)
        row["dependencies"] = sorted(deps)
        related = set(row["manuals"])
        for action in row["actions"]:
            related.update(manual_tools[action])
        # Source references in grounded manuals also bind non-tool owners.
        for file in row["files"]:
            related.update(references[file])
        row["manuals"] = sorted(related | {row["manual"]})
        if row["manual"] == "neyvia" and related:
            row["manual"] = sorted(related)[0]
        if row["manual"] not in written:
            raise ValueError("Module lacks an existing CL manual: " + identity)
        if not row["optional"] and not row["ownerSurface"]:
            row["ownerSurface"] = "Neyvia / " + row["manual"]
        if not row["purpose"]:
            # A file that says nothing about itself is described by the manual that covers it; when that is only the
            # general neyvia manual, the row says plainly that the file is undescribed instead of inventing a purpose.
            described = descriptions.get(row["manual"]) or row["manual"]
            if row["id"].startswith("manual."):
                row["purpose"] = "Executable manual: " + described + "."
            elif row["manual"] != "neyvia":
                row["purpose"] = "Part of " + row["manual"] + ": " + described + "."
            else:
                kind = row["id"].split(".")[0]
                row["purpose"] = "No description in the file yet (" + ("an " if kind[0] in "aeiou" else "a ") + kind + " file); see the neyvia manual."
        for field in ("actions", "settings", "events", "contracts", "outcomeContracts", "publicApi"):
            row[field] = sorted(set(row[field]))
        for dep in row["dependencies"]:
            if dep not in modules:
                raise ValueError("Unknown module dependency: " + identity + " -> " + dep)
    # Connector owners are explicit manual action groups as well as source files.
    for connectors in (facts["connectors"] for row, facts in manuals if facts["connectors"]):
        for connector, actions in connectors.items():
            modules["connector." + connector] = {"id": "connector." + connector, "name": connector.title(),
                "purpose": "Game development integration described by game-dev.cl for " + connector.title() + ".",
                "files": [], "manual": "game-dev", "manuals": ["game-dev"], "actions": actions,
                "settings": [], "events": [], "dependencies": ["backend.neyvia_gamedev"],
                "ownerSurface": "Game development", "optional": False, "publicApi": actions, "contracts": ["modules.verify-map"]}
    reader.save()
    return {"schema": "neyvia.module-registry.v1", "scopes": SCOPES, "excludedDirectories": sorted(EXCLUDED),
            "ownedFiles": files, "sourceHashes": {file: reader.digest(file) for file in files if is_source_file(file)},
            "generatorSources": source_hashes(GENERATOR_SOURCES),
            "configurationHashes": configuration_hashes(),
            "modules": sorted(modules.values(), key=lambda row: row["id"])}


def _some(names, limit=12):
    names = sorted(names)
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def drift(actual, reader):
    """Why the committed map is not the map of these files: one line per reason, each naming the files. Empty: it is."""
    files = inventory(reader)
    sources = [file for file in files if is_source_file(file)]
    reader.read(sources, facts=False)
    hashes = {file: reader.digest(file) for file in sources}
    absent = _parts_not_carried()
    carried = _carried(actual, absent)
    recorded = carried.get("sourceHashes") or {}
    owned = set(carried.get("ownedFiles") or [])
    lines = []
    for said, names in (("changed", [file for file in hashes if file in recorded and recorded[file] != hashes[file]]),
                        ("new", set(files) - owned), ("gone", owned - set(files))):
        if names:
            lines.append(f"{said}: {_some(names)}")
    moved = [name for name, digest in {**source_hashes(GENERATOR_SOURCES), **configuration_hashes()}.items()
             if {**(actual.get("generatorSources") or {}), **(actual.get("configurationHashes") or {})}.get(name) != digest]
    if moved and not any(name in line for name in moved for line in lines):
        lines.append("made by other code or settings: " + _some(moved))
    if not lines and (_owned_drift(actual, files, hashes, absent) or actual.get("scopes") != SCOPES):
        lines.append("the map lists other files or folders than this tree has")
    return lines


def check(reader=None):
    if not REGISTRY.is_file():raise ValueError('Module registry is missing; generate it first')
    actual=json.loads(REGISTRY.read_text(encoding='utf-8'))
    reader = reader or _reader()
    drifted = drift(actual, reader)
    if drifted:
        reader.save()
        raise ValueError("Module map drifted; run scripts/generate_module_map.py, review and commit. " + "; ".join(drifted))
    files = inventory(reader)
    absent = _parts_not_carried()
    carried = _carried(actual, absent)
    owned=[file for row in carried['modules'] for file in row['files']]
    if set(owned) != set(files) or len(owned) != len(set(owned)):
        raise ValueError('Module ownership has missing, unrelated or duplicate files')
    identities={row['id'] for row in actual['modules']}
    if len(identities) != len(actual['modules']) or any(set(row['dependencies'])-identities for row in actual['modules']):
        raise ValueError('Module dependencies or identities are invalid')
    optional={file:row['id'] for row in manifests() for file in row['files']}
    if any(row['id'] != optional.get(file,file_identity(file)) for row in actual['modules'] for file in row['files']):
        raise ValueError('Source was reassigned to an unrelated module')
    pages = {path.relative_to(REPO).as_posix(): content for path, content in documentation(actual).items()}
    # A release does not carry every part: MODULES.md sits beside the source, not in the service.
    pages = {name: content for name, content in pages.items() if name.split("/")[0] not in absent}
    reader.read(pages, facts=False)
    other = [name for name, content in pages.items() if reader.digest(name) != hashlib.sha256(content.encode("utf-8")).hexdigest()]
    if other:
        raise ValueError("Generated module documentation drifted: " + _some(other))
    folders = {name.split("/")[1].casefold() for name in pages if name.startswith("modules/")}  # Windows keeps the case a folder was made with
    stale = [path.relative_to(REPO).as_posix() for path in (REPO / "modules").glob("*/README.md") if path.parent.name.casefold() not in folders]
    if stale:
        raise ValueError("Module documentation has stale owners; regenerate the map. No module is left for: " + _some(stale))
    reader.save()
    owned = {file for row in actual["modules"] for file in row["files"]}
    if any(private_source(file) for file in owned | set(actual["sourceHashes"])):
        raise ValueError("Private runtime configuration leaked into the source map")
    from .neyvia_modules import call
    for file in PRIVATE_SOURCE_PATHS:
        try:
            call(None, "modules.source", {"id": "", "path": file})
        except PermissionError:
            continue
        raise ValueError("Module source API did not refuse private configuration")
    return {"ok": True, "modules": len(carried["modules"]), "files": len(files),
            "sourceFiles": len(carried["sourceHashes"]), "configurationInputs": len(CONFIGURATION_INPUTS),
            "publicSources": {"privateExcluded": True, "privateReadRefused": True},
            "missingFiles": [], "missingActions": [], "unownedFiles": []}


def documentation(data):
    pages = {}
    # JSX and its stylesheet can differ only in case (NxChat / nxChat). Give both
    # module entries one document path on every OS; Windows cannot hold two.
    directories = {}
    for row in data["modules"]:
        directories.setdefault(row["id"].casefold(), row["id"])
    index = ["# Neyvia modules", "", "Generated from source ownership, exported APIs, imports and executable CL manuals. Regenerate with `scripts/generate_module_map.py`; `run modules.verify-map()` and the CL compiler's `--check` reject drift.", "",
        "Apps and mods reuse the stable [neyvia-sdk](packages/neyvia-sdk/README.md) boundary. Internal module exports below describe today's source; only documented SDK APIs are compatibility promises. See [Building apps and mods](docs/BUILDING_APPS_AND_MODS.md).", "",
        "| Module | Purpose | API and manual |", "|---|---|---|"]
    for row in data["modules"]:
        directory = REPO / "modules" / directories[row["id"].casefold()]
        readme = directory / "README.md"
        content = ["# " + row["name"], "", row["purpose"].rstrip(), "",
            "- **Public API:** " + (", ".join("`" + name + "`" for name in row["publicApi"] + row["actions"]) or "No separately exported API; use the owning module.") + ".",
            "- **Manual:** " + ", ".join("[" + name + ".cl](../../manuals/cl/" + name + ".cl)" for name in row["manuals"]) + ".",
            "- **Contracts:** " + ", ".join("`run " + name + "()`" for name in row["contracts"]) + ".",
            "- **Outcome contracts:** " + (", ".join('`'+name+'`' for name in row.get('outcomeContracts',[])) or 'No outcome binding yet') + ".",
            "- **Dependencies:** " + (", ".join("[" + name + "](../" + directories[name.casefold()] + "/README.md)" for name in row["dependencies"]) or "None statically declared") + ".",
            "- **Owner:** " + row["ownerSurface"] + ".",
            "- **Files:** " + (", ".join("[" + name + "](../../" + name + ")" for name in row["files"]) or "Connector facade; implementation belongs to its dependencies") + ".", ""]
        pages[readme] = pages.get(readme, "") + ("\n" if readme in pages else "") + "\n".join(content)
        index.append("| [" + row["id"] + "](modules/" + directories[row["id"].casefold()] + "/README.md) | " + row["purpose"].replace("|", " / ") + " | " + row["manual"] + " |")
    pages[REPO / "MODULES.md"] = "\n".join(index) + "\n"
    return pages
