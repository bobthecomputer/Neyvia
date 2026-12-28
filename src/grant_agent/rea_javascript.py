"""Static JavaScript / Electron application graph: modules, import edges, Electron boundaries (windows, preload, IPC, contextBridge), native add-ons, routes.

Reads an extracted tree or an ASAR archive; never executes any script. Every relationship is a
syntax observation (regex over source text) and is labelled so; a unique exact IPC channel literal
on both sides is the only inferred pairing. Minified bundles are inventoried but not expanded.
"""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath

from .rea_formats import asar_files, asar_header

JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
SKIP_DIRECTORIES = {".git", "__pycache__", ".cache", "coverage"}
MAX_MODULES = 4000
MAX_SOURCE_BYTES = 6 * 1024 * 1024
REQUIRE = re.compile(r"""\brequire\s*\(\s*['"`]([^'"`\n]+)['"`]\s*\)""")
# What stands before "from" begins with a letter or a bracket and has an end: a script with a long run of spaces after
# "import" took minutes when both this part and the space around it could match them.
IMPORT_FROM = re.compile(r"""\b(?:import|export)\s+(?:[\w*{},$][\w*\s{},$]{0,20000}?\sfrom\s+)?['"]([^'"\n]+)['"]""")
IMPORT_DYNAMIC = re.compile(r"""\bimport\s*\(\s*['"`]([^'"`\n]+)['"`]\s*\)""")
IPC_MAIN = re.compile(r"""\bipcMain\s*\.\s*(on|once|handle|handleOnce|removeHandler)\s*\(\s*['"`]([^'"`\n]+)['"`]""")
IPC_RENDERER = re.compile(r"""\bipcRenderer\s*\.\s*(send|sendSync|invoke|on|once|postMessage|sendTo)\s*\(\s*['"`]([^'"`\n]+)['"`]""")
WEB_CONTENTS_SEND = re.compile(r"""\.webContents\s*\.\s*send\s*\(\s*['"`]([^'"`\n]+)['"`]""")
CONTEXT_BRIDGE = re.compile(r"""\bcontextBridge\s*\.\s*exposeInMainWorld\s*\(\s*['"`]([^'"`\n]+)['"`]""")
BROWSER_WINDOW = re.compile(r"""new\s+(?:electron\.)?BrowserWindow\s*\(""")
WEB_PREFERENCE = re.compile(r"""\b(nodeIntegration|contextIsolation|sandbox|webSecurity|allowRunningInsecureContent|enableRemoteModule|nodeIntegrationInWorker|experimentalFeatures)\s*:\s*(true|false)""")
PRELOAD = re.compile(r"""\bpreload\s*:\s*([^,\n}]+)""")
LOAD_URL = re.compile(r"""\.load(URL|File)\s*\(\s*(['"`][^'"`\n]*['"`]|[^)\n]+)""")
NATIVE_SUFFIX = re.compile(r"""\.node['"`]""")
NATIVE_CALL = re.compile(r"""\bprocess\.dlopen\s*\(|\bbindings\s*\(\s*['"`]([^'"`\n]+)['"`]""")
CHILD_PROCESS = re.compile(r"""\b(execSync|exec|spawn|spawnSync|execFile|execFileSync|fork)\s*\(""")
EVAL = re.compile(r"""\b(eval)\s*\(|\bnew\s+Function\s*\(""")
URL_LITERAL = re.compile(r"""['"`](https?://[^'"`\s<>]{6,200})['"`]""")
ROUTE = re.compile(r"""\b(?:app|router|server|api)\s*\.\s*(get|post|put|delete|patch|all|use)\s*\(\s*['"`](/[^'"`\n]*)['"`]""")
SOURCE_MAP = re.compile(r"""//[#@]\s*sourceMappingURL=([^\s]+)""")
SHELL_OPEN = re.compile(r"""\bshell\s*\.\s*(openExternal|openPath|showItemInFolder)\s*\(""")
SCRIPT_TAG = re.compile(r"""<script[^>]*\bsrc\s*=\s*['"]([^'"]+)['"]""", re.IGNORECASE)
BUNDLERS = (("webpack", re.compile(r"__webpack_require__|webpackChunk|webpackJsonp")), ("vite", re.compile(r"__vite__|/@vite/|vite:preloadError")),
            ("esbuild", re.compile(r"__esbuild|__toESM\(|__commonJS\(")), ("rollup", re.compile(r"rollup|__rollup")), ("parcel", re.compile(r"parcelRequire")),
            ("bun", re.compile(r"__require\s*=\s*import\.meta\.require")), ("turbopack", re.compile(r"__turbopack")))


class Source:
    """One file from a directory tree or an ASAR, read on demand and bounded."""

    def __init__(self, logical: str, size: int, reader):
        self.logical, self.size, self._reader = logical, size, reader
        self.suffix = PurePosixPath(logical).suffix.lower()

    def text(self) -> str | None:
        if self.size > MAX_SOURCE_BYTES:
            return None
        try:
            return self._reader().decode("utf-8", "replace")
        except (OSError, ValueError):
            return None


def _read_bounded(file: Path, limit: int) -> bytes:
    with file.open("rb") as stream:
        return stream.read(limit)


def collect_sources(path: Path, *, include_dependencies: bool = False) -> tuple[list[Source], dict]:
    """All inventoried files (bounded) with a reader; node_modules excluded unless asked."""
    path = Path(path)
    inventory = {"files": 0, "bytes": 0, "byExtension": {}, "nodeModulesSkipped": 0, "truncated": False, "container": None}
    sources: list[Source] = []
    if path.is_file():
        inventory["container"] = "asar"
        parsed = asar_header(path)
        header, base = parsed["header"], parsed["base"]
        unpacked_root = Path(str(path) + ".unpacked")

        def read_entry(row):
            if row["unpacked"]:
                from .rea_formats import asar_read_unpacked
                return asar_read_unpacked(path, row["path"], max_bytes=MAX_SOURCE_BYTES)
            with path.open("rb") as stream:
                stream.seek(base + int(row["offset"] or 0))
                return stream.read(min(int(row["bytes"] or 0), MAX_SOURCE_BYTES))

        for row in asar_files(header):
            parts = row["path"].split("/")
            if "node_modules" in parts and not include_dependencies:
                inventory["nodeModulesSkipped"] += 1
                continue
            inventory["files"] += 1
            inventory["bytes"] += row["bytes"]
            suffix = PurePosixPath(row["path"]).suffix.lower() or "<none>"
            inventory["byExtension"][suffix] = inventory["byExtension"].get(suffix, 0) + 1
            if len(sources) >= MAX_MODULES:
                inventory["truncated"] = True
                continue
            logical = row["path"]
            sources.append(Source(logical, row["bytes"], lambda row=row: read_entry(row)))
        return sources, inventory
    inventory["container"] = "directory"
    import os
    for directory, folders, files in os.walk(path, followlinks=False):
        folders[:] = sorted(f for f in folders if f not in SKIP_DIRECTORIES and not (f == "node_modules" and not include_dependencies))
        if "node_modules" in Path(directory).parts and not include_dependencies:
            continue
        for name in sorted(files):
            full = Path(directory) / name
            try:
                if full.is_symlink() or not full.is_file():
                    continue  # links are never followed: a planted link could point at files outside the application
                size = full.stat().st_size
            except OSError:
                continue
            inventory["files"] += 1
            inventory["bytes"] += size
            suffix = full.suffix.lower() or "<none>"
            inventory["byExtension"][suffix] = inventory["byExtension"].get(suffix, 0) + 1
            if len(sources) >= MAX_MODULES:
                inventory["truncated"] = True
                continue
            logical = full.relative_to(path).as_posix()
            sources.append(Source(logical, size, lambda full=full: _read_bounded(full, MAX_SOURCE_BYTES)))
    skipped_dir = path / "node_modules"
    if skipped_dir.is_dir() and not include_dependencies:
        inventory["nodeModulesSkipped"] = sum(1 for _ in skipped_dir.rglob("package.json"))
    inventory["byExtension"] = dict(sorted(inventory["byExtension"].items(), key=lambda kv: -kv[1])[:40])
    return sources, inventory


def analyze_application(path: Path, *, source_paths: list[str] | None = None, include_dependencies: bool = False, module_limit: int = 200) -> dict:
    sources, inventory = collect_sources(path, include_dependencies=include_dependencies)
    by_path = {s.logical: s for s in sources}
    limitations = []
    package = None
    package_source = by_path.get("package.json") or next((s for s in sources if s.logical.endswith("/package.json") and s.logical.count("/") == 1), None)
    if package_source:
        try:
            package = json.loads(package_source.text() or "{}")
        except ValueError:
            limitations.append("package.json is not valid JSON")
    manifest = _package_summary(package) if isinstance(package, dict) else None
    selected = [s for s in sources if s.suffix in JS_SUFFIXES or s.suffix in {".html", ".htm"}]
    if source_paths:
        wanted = set(source_paths)
        selected = [s for s in selected if s.logical in wanted]
        missing = sorted(wanted - {s.logical for s in selected})
        if missing:
            limitations.append(f"Selected source paths not in the inventory: {missing[:10]}")
    modules, edges, externals, electron, routes, urls, findings = [], [], {}, _electron_state(), [], {}, []
    ipc_main, ipc_renderer, preload_literals = {}, {}, set()
    for source in selected:
        text = source.text()
        if text is None:
            limitations.append(f"{source.logical} exceeds the 6 MiB per-file read budget; inventoried only")
            modules.append({"path": source.logical, "bytes": source.size, "role": "oversized", "minified": None, "bundler": None, "imports": [], "sourceMap": None})
            continue
        if source.suffix in {".html", ".htm"}:
            scripts = SCRIPT_TAG.findall(text)
            modules.append({"path": source.logical, "bytes": source.size, "role": "page", "scripts": scripts[:50], "minified": False, "bundler": None, "imports": [], "sourceMap": None})
            for script in scripts:
                target = _resolve(source.logical, script, by_path)
                edges.append({"from": source.logical, "to": target or script, "kind": "script-tag", "resolved": bool(target)})
            continue
        facts = _module_facts(text, source)
        module = {"path": source.logical, "bytes": source.size, "lines": facts["lines"], "minified": facts["minified"], "bundler": facts["bundler"],
                  "sourceMap": facts["sourceMap"], "imports": facts["imports"][:200], "exports": facts["exports"], "role": "module"}
        for specifier in facts["imports"]:
            if specifier.startswith((".", "/")) or specifier.startswith("#"):
                target = _resolve(source.logical, specifier, by_path)
                edges.append({"from": source.logical, "to": target or specifier, "kind": "import", "resolved": bool(target)})
            else:
                name = specifier if not specifier.startswith("@") else "/".join(specifier.split("/")[:2])
                name = name.split("/")[0] if not name.startswith("@") else name
                externals[name] = externals.get(name, 0) + 1
        for action, channel in facts["ipcMain"]:
            ipc_main.setdefault(channel, []).append({"module": source.logical, "action": action})
        for action, channel in facts["ipcRenderer"]:
            ipc_renderer.setdefault(channel, []).append({"module": source.logical, "action": action})
        for channel in facts["webContentsSend"]:
            ipc_main.setdefault(channel, []).append({"module": source.logical, "action": "webContents.send"})
        if facts["ipcMain"] or facts["browserWindows"]:
            module["role"] = "electron-main"
            electron["mainModules"].append(source.logical)
        if facts["contextBridge"]:
            module["role"] = "electron-preload"
            electron["preloadModules"].append(source.logical)
            electron["contextBridgeKeys"].extend({"module": source.logical, "key": key} for key in facts["contextBridge"])
        if facts["ipcRenderer"] and not facts["contextBridge"]:
            module["role"] = "electron-renderer" if module["role"] == "module" else module["role"]
        for window in facts["browserWindows"]:
            window["module"] = source.logical
            electron["browserWindows"].append(window)
            if window.get("preload"):
                preload_literals.add(window["preload"])
        electron["nativeModules"].extend({"module": source.logical, "request": request} for request in facts["nativeModules"])
        if facts["childProcess"]:
            findings.append({"kind": "child-process", "module": source.logical, "calls": facts["childProcess"], "confidence": "observed"})
        if facts["eval"]:
            findings.append({"kind": "dynamic-code", "module": source.logical, "count": facts["eval"], "confidence": "observed"})
        if facts["shellOpen"]:
            findings.append({"kind": "shell-open", "module": source.logical, "calls": facts["shellOpen"], "confidence": "observed"})
        for method, route in facts["routes"]:
            routes.append({"module": source.logical, "method": method.upper(), "path": route})
        for url in facts["urls"]:
            urls.setdefault(url, []).append(source.logical)
        if facts["loadUrl"]:
            electron["loads"].extend({"module": source.logical, "kind": kind, "target": target} for kind, target in facts["loadUrl"])
        modules.append(module)
    if manifest and manifest.get("main"):
        main_target = _resolve("", manifest["main"], by_path) or manifest["main"]
        for module in modules:
            if module["path"] == main_target:
                module["role"] = "entry" if module["role"] == "module" else module["role"]
                module["entry"] = True
    for literal in preload_literals:
        for module in modules:
            if module["path"].endswith(literal.strip("./")) or literal.split("/")[-1] == module["path"].split("/")[-1]:
                module["role"] = "electron-preload"
    electron["isElectron"] = bool(electron["mainModules"] or electron["preloadModules"] or (manifest and ("electron" in (manifest.get("devDependencies") or []) or "electron" in (manifest.get("dependencies") or []))))
    electron["ipc"] = _pair_ipc(ipc_main, ipc_renderer)
    for window in electron["browserWindows"]:
        prefs = window.get("webPreferences", {})
        if prefs.get("nodeIntegration") is True:
            findings.append({"kind": "node-integration-enabled", "module": window["module"], "confidence": "observed", "note": "Renderer scripts can require Node modules"})
        if prefs.get("contextIsolation") is False:
            findings.append({"kind": "context-isolation-disabled", "module": window["module"], "confidence": "observed"})
        if prefs.get("webSecurity") is False:
            findings.append({"kind": "web-security-disabled", "module": window["module"], "confidence": "observed"})
    unresolved = [e for e in edges if not e["resolved"] and e["kind"] == "import"]
    if inventory["truncated"]:
        limitations.append(f"Inventory stopped at {MAX_MODULES} files; relationships beyond it are unknown")
    if source_paths:
        limitations.append("Source selection in effect: modules outside it and their relationships are unknown")
    limitations.append("Relationships are static syntax observations; runtime registration, reachability and defaults are not established")
    return {"manifest": manifest, "inventory": inventory, "modules": modules[:module_limit], "moduleCount": len(modules), "moduleListTruncated": len(modules) > module_limit,
            "edges": edges[:5000], "edgeCount": len(edges), "unresolvedImports": len(unresolved), "externals": dict(sorted(externals.items(), key=lambda kv: -kv[1])[:200]),
            "electron": electron, "routes": routes[:500], "urls": [{"url": url, "modules": mods[:5]} for url, mods in sorted(urls.items())][:300],
            "findings": findings[:500], "limitations": limitations, "untrustedContent": True}


def _package_summary(package: dict) -> dict:
    return {"name": package.get("name"), "version": package.get("version"), "main": package.get("main"), "type": package.get("type"),
            "description": (package.get("description") or "")[:300], "bin": package.get("bin"), "scripts": sorted((package.get("scripts") or {}).keys())[:50],
            "dependencies": sorted((package.get("dependencies") or {}).keys()), "devDependencies": sorted((package.get("devDependencies") or {}).keys()),
            "dependencyVersions": {k: str(v) for k, v in (package.get("dependencies") or {}).items()},
            "electronVersion": (package.get("devDependencies") or {}).get("electron") or (package.get("dependencies") or {}).get("electron"),
            "engines": package.get("engines"), "build": {k: package["build"].get(k) for k in ("appId", "productName", "asar", "asarUnpack")} if isinstance(package.get("build"), dict) else None}


def _electron_state() -> dict:
    return {"isElectron": False, "mainModules": [], "preloadModules": [], "browserWindows": [], "contextBridgeKeys": [], "nativeModules": [], "loads": [], "ipc": None}


def _module_facts(text: str, source: Source) -> dict:
    lines = text.count("\n") + 1
    minified = len(text) > 2000 and len(text) / lines > 400
    imports = []
    for regex in (REQUIRE, IMPORT_FROM, IMPORT_DYNAMIC):
        imports.extend(regex.findall(text))
    seen, unique = set(), []
    for specifier in imports:
        if specifier not in seen:
            seen.add(specifier)
            unique.append(specifier)
    exports = {"esm": bool(re.search(r"^[^\S\n]*export\s", text, re.MULTILINE)), "commonjs": "module.exports" in text or "exports." in text}
    windows = []
    for match in BROWSER_WINDOW.finditer(text):
        snippet = text[match.end():match.end() + 1500]
        preferences = {key: value == "true" for key, value in WEB_PREFERENCE.findall(snippet)}
        preload = PRELOAD.search(snippet)
        windows.append({"offset": match.start(), "webPreferences": preferences, "preload": preload.group(1).strip().strip("'\"`") if preload else None,
                        "preloadIsLiteral": bool(preload and preload.group(1).strip()[:1] in "'\"`")})
    return {"lines": lines, "minified": minified, "imports": unique, "exports": exports,
            "bundler": next((name for name, regex in BUNDLERS if regex.search(text)), None), "sourceMap": (SOURCE_MAP.search(text) or [None, None])[1] if SOURCE_MAP.search(text) else None,
            "ipcMain": IPC_MAIN.findall(text), "ipcRenderer": IPC_RENDERER.findall(text), "webContentsSend": WEB_CONTENTS_SEND.findall(text),
            "contextBridge": CONTEXT_BRIDGE.findall(text), "browserWindows": windows,
            "nativeModules": _native_requests(text)[:50],
            "childProcess": sorted(set(CHILD_PROCESS.findall(text))), "eval": len(EVAL.findall(text)), "shellOpen": sorted(set(SHELL_OPEN.findall(text))),
            "routes": ROUTE.findall(text)[:200], "urls": sorted(set(URL_LITERAL.findall(text)))[:100],
            "loadUrl": [(kind, target.strip().strip("'\"`")[:300]) for kind, target in LOAD_URL.findall(text)][:20]}


def _native_requests(text: str) -> list[str]:
    """Quoted path literals ending in .node (a slash somewhere in the literal), plus process.dlopen / bindings() calls."""
    found = []
    for match in NATIVE_SUFFIX.finditer(text):
        quote = match.group(0)[-1]
        start = text.rfind(quote, max(0, match.start() - 300), match.start())
        if start < 0:
            continue
        literal = text[start + 1:match.start() + 5]
        if ("/" in literal or "\\" in literal) and "\n" not in literal:
            found.append(literal)
    for match in NATIVE_CALL.finditer(text):
        found.append(match.group(1) or "process.dlopen")
    return found


def _resolve(importer: str, specifier: str, by_path: dict) -> str | None:
    if specifier.startswith("#"):
        return None
    base = PurePosixPath(importer).parent if importer else PurePosixPath("")
    candidate = (base / specifier) if not specifier.startswith("/") else PurePosixPath(specifier.lstrip("/"))
    parts = []
    for part in candidate.parts:
        if part == "..":
            if parts:
                parts.pop()
        elif part != ".":
            parts.append(part)
    normalized = "/".join(parts)
    options = [normalized] + [normalized + ext for ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".node")] + [normalized + "/index" + ext for ext in (".js", ".mjs", ".cjs", ".ts")]
    for option in options:
        if option in by_path:
            return option
    return None


def _pair_ipc(ipc_main: dict, ipc_renderer: dict) -> dict:
    pairs, main_only, renderer_only = [], [], []
    for channel in sorted(set(ipc_main) | set(ipc_renderer)):
        main_side, renderer_side = ipc_main.get(channel, []), ipc_renderer.get(channel, [])
        if main_side and renderer_side:
            pairs.append({"channel": channel, "main": main_side[:10], "renderer": renderer_side[:10], "confidence": "inferred", "basis": "unique exact literal on both sides"})
        elif main_side:
            main_only.append({"channel": channel, "main": main_side[:10]})
        else:
            renderer_only.append({"channel": channel, "renderer": renderer_side[:10]})
    return {"pairs": pairs[:500], "mainOnly": main_only[:500], "rendererOnly": renderer_only[:500], "channelCount": len(set(ipc_main) | set(ipc_renderer))}


def trace_feature(analysis: dict, seed: str, *, direction: str = "both", depth: int = 3, limit: int = 200) -> dict:
    """Follow import/script edges from modules matching ``seed`` (path substring or IPC channel); static containment only."""
    seed_lower = seed.lower()
    direction = {"up": "incoming", "down": "outgoing", "callers": "incoming", "callees": "outgoing"}.get(str(direction).lower(), str(direction).lower())
    if direction not in {"both", "incoming", "outgoing"}:
        raise ValueError("direction must be both, up (incoming) or down (outgoing)")
    start = {m["path"] for m in analysis["modules"] if seed_lower in m["path"].lower()}
    ipc = analysis.get("electron", {}).get("ipc") or {}
    for pair in ipc.get("pairs", []) + ipc.get("mainOnly", []) + ipc.get("rendererOnly", []):
        if pair["channel"].lower() == seed_lower or seed_lower in pair["channel"].lower():
            for side in ("main", "renderer"):
                for row in pair.get(side, []):
                    start.add(row["module"])
    if not start:
        return {"seed": seed, "matched": [], "reached": [], "edges": [], "limitations": ["No module path or IPC channel matches the seed"]}
    outgoing, incoming = {}, {}
    for edge in analysis["edges"]:
        outgoing.setdefault(edge["from"], []).append(edge)
        incoming.setdefault(edge["to"], []).append(edge)
    reached, frontier, used, level = set(start), set(start), [], 0
    while frontier and level < depth and len(reached) < limit:
        next_frontier = set()
        for node in frontier:
            if direction in {"both", "outgoing"}:
                for edge in outgoing.get(node, []):
                    used.append(edge)
                    if edge["to"] not in reached:
                        next_frontier.add(edge["to"])
            if direction in {"both", "incoming"}:
                for edge in incoming.get(node, []):
                    used.append(edge)
                    if edge["from"] not in reached:
                        next_frontier.add(edge["from"])
        reached |= next_frontier
        frontier = next_frontier
        level += 1
    return {"seed": seed, "matched": sorted(start), "reached": sorted(reached)[:limit], "edges": used[:1000], "depthUsed": level,
            "truncated": len(reached) >= limit or bool(frontier), "limitations": ["Reached modules are containment/import neighbours, not proven feature participants"]}
