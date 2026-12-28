"""neyvia.rea.*: reverse-engineering tools adapted from morluto/rea (MIT) for Neyvia's harness.

Every answer is an Evidence record: what was looked at (subject with hash), which provider produced
it (Neyvia's own readers, the pinned rea-agents CLI, or an external vulnerability service), how it
was produced (operation + parameters), how sure it is (observed / derived / inferred), on what
authority, with its limitations. Records are kept under <state root>/.neyvia/rea/evidence and
linked by id; open questions live in a residual-unknowns ledger beside them.

Analysed content is untrusted target data. Nothing here executes a target; the only processes
started are the read-only rea-agents CLI (allow-listed commands) and, through the gamedev mod tools,
a headless sandbox copy of a game the user chose.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .native_access import is_program_folder
from .read_apart import read_apart
from .state_recovery import read_saved
from .rea_formats import (FormatError, Mapped, asar_files, asar_header, detect_format, extract_strings, go_buildinfo, inspect_sqlite, inventory_tar, inventory_zip,
                          parse_elf, parse_macho, parse_pe, rust_audit_info, section_lookup_for, subject_for)

REA_AGENTS_VERSION = "6.5.0"
PROVIDER = "neyvia-rea@1"
TEXT = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
MAX_RECORD_BYTES = 2 * 1024 * 1024
MAX_INDEX_ROWS = 20000
_lock = threading.Lock()

# Upstream commands that only read local artifacts (no capture, debugger, device, network or process attach).
UPSTREAM_READ_ONLY = frozenset({
    "inspect-artifact", "inspect-binary-layout", "inspect-managed-artifact", "inspect-managed-members", "inspect-managed-native-boundaries",
    "inspect-pe-resources", "inspect-go-binary", "inspect-rust-binary", "inspect-sqlite-database", "inspect-electron-fuses", "inspect-plist",
    "inspect-macho", "inspect-wasm-artifact", "inspect-evidence-bundle", "inspect-analysis-view", "inspect-android-package", "search-android-classes",
    "inspect-android-class", "identify-flutter-build", "inspect-dart-aot", "inspect-firmware-regions", "inspect-pcap-capture", "inspect-web-network-capture",
    "inspect-keyed-archive", "inspect-asset-catalog", "inspect-signature", "analyze-javascript-application", "compare-managed-members",
    "compare-javascript-export-shapes", "compare", "evaluate-reconstruction-coverage", "demangle-swift", "doctor", "providers", "capabilities",
})
SENSITIVE_NAME = re.compile(r"(^|[\\/])(\.codex[\\/]auth\.json|\.ssh|\.aws|\.gnupg|\.azure|\.kube|\.docker[\\/]config\.json|\.netrc|\.npmrc|\.pypirc|\.git-credentials)($|[\\/])", re.I)
SENSITIVE_FILE = re.compile(r"(^|[\\/])([^\\/]*(credential|secret|password|passwd|token|api[-_]?key|private[-_]?key|id_rsa|id_ed25519|runbook)[^\\/]*|\.env(\.[^\\/]*)?|[^\\/]*\.(pem|key|dpapi|pfx|p12|kdbx))$", re.I)

DEFINITIONS = [
    ("rea.inspect", "Identify any local artifact (binary, managed assembly, Electron app, archive, SQLite, game folder) from its bytes: format, hash, headline facts and the next probes. Read-only; records Evidence.",
     {"path": TEXT, "hash": {**BOOL, "description": "Hash the file (default true; large files take time)"}}, ["path"]),
    ("rea.binary", "Parse a PE/ELF/Mach-O without running it: headers, sections with entropy, imports, exports, debug/PDB, CLR, resources and version info, signature presence, mitigations, Go/Rust build info.",
     {"path": TEXT, "view": {"type": "string", "enum": ["summary", "full", "imports", "exports", "sections", "resources", "mitigations"], "description": "Default summary"}}, ["path"]),
    ("rea.strings", "Extract printable strings from a binary with section attribution; filter by regex, page with offset/limit.",
     {"path": TEXT, "pattern": TEXT, "minLength": INT, "offset": INT, "limit": INT, "encoding": {"type": "string", "enum": ["ascii", "utf-16le", "both"]}}, ["path"]),
    ("rea.managed", "Read a .NET assembly's metadata without loading it: identity and references, types (query/namespace/base type), members of one type with signatures and P/Invokes, or string literals.",
     {"path": TEXT, "view": {"type": "string", "enum": ["identity", "types", "members", "pinvokes", "literals"]}, "type": {"type": "string", "description": "Full type name for view=members"},
      "query": TEXT, "namespace": TEXT, "extends": TEXT, "offset": INT, "limit": INT}, ["path"]),
    ("rea.managed_calls", "Trace .NET IL without execution: who calls a method or reads a field (target), which methods use a string literal (literal), or everything one method references (method).",
     {"path": TEXT, "target": {"type": "string", "description": "Substring of the callee display, e.g. Namespace.Type::Method"}, "literal": TEXT, "method": {"type": "string", "description": "Type::Method to list its references"},
      "limit": INT, "maxMethods": INT}, ["path"]),
    ("rea.javascript", "Statically reconstruct a JavaScript/Electron application (folder or app.asar): manifest, modules and roles, require graph, Electron main/preload/renderer, IPC channels, routes, URLs and risk findings; optional feature trace.",
     {"path": TEXT, "includeDependencies": BOOL, "sourcePaths": {"type": "array", "items": TEXT}, "trace": {"type": "object", "properties": {"seed": TEXT, "direction": {"type": "string", "enum": ["up", "down", "both"]}, "depth": INT}},
      "moduleLimit": INT}, ["path"]),
    ("rea.archive", "Inventory a zip/jar/apk/unitypackage, tar or Electron asar without extracting: entries, sizes, compression, optional hashes; page and filter.",
     {"path": TEXT, "pattern": TEXT, "offset": INT, "limit": INT, "hash": BOOL}, ["path"]),
    ("rea.sqlite", "Read a SQLite database without changing it: schema, or rows of one table with chosen columns. Recent changes in a -wal file beside it are read too.",
     {"path": TEXT, "table": TEXT, "columns": {"type": "array", "items": TEXT}, "limit": INT}, ["path"]),
    ("rea.game", "Detect a game's engine, version, data layout and modding surface (loaders present, mods folder, manifest, enable step, headless run) from its folder or executable.",
     {"path": TEXT}, ["path"]),
    ("rea.hashlink", "Read HashLink bytecode (a .hl file, hlboot.dat, or a game exe with it embedded, e.g. Northgard): summary, classes by regex, one class's fields and methods with source file:line, one function's signature, calls, callers and string literals, or the functions that use a string. Use it to find what to hook.",
     {"path": TEXT, "view": {"type": "string", "enum": ["summary", "classes", "class", "function", "instructions", "literal"]},
      "query": {"type": "string", "description": "classes: regex; class: full class name; function: full name, short name or findex; literal: text"}, "limit": INT, "offset": {**INT, "minimum": 0}}, ["path"]),
    ("rea.compare", "Compare two artifacts (imports/exports/sections/managed types/package manifests) or two Evidence records by id; reports added, removed and changed facts.",
     {"left": TEXT, "right": TEXT, "view": {"type": "string", "enum": ["auto", "binary", "managed", "evidence"]}}, ["left", "right"]),
    ("rea.upstream", "Run one allow-listed read-only command of the pinned rea-agents CLI (morluto/rea) on a local artifact and record its JSON as Evidence from provider rea-agents.",
     {"command": {"type": "string", "description": "One of neyvia.rea.providers().upstream.commands"}, "path": TEXT, "args": {"type": "array", "items": TEXT, "description": "Extra --flags only"}, "timeoutSeconds": INT}, ["command"]),
    ("rea.providers", "What this toolset can do here: readers, upstream rea-agents availability and commands, native engines, vulnerability sources and cache state.", {}, []),
    ("rea.evidence", "List or fetch Evidence records: by id, or filtered by subject path/name, operation and age.",
     {"evidenceId": TEXT, "subject": TEXT, "operation": TEXT, "limit": INT, "offset": INT}, []),
    ("rea.evidence_export", "Write selected (or all) Evidence records plus the unknowns ledger as one JSON bundle into the workspace.",
     {"path": TEXT, "evidenceIds": {"type": "array", "items": TEXT}, "subject": TEXT}, ["path"]),
    ("rea.unknowns", "Residual-unknowns ledger: open questions the evidence could not answer, with the next probe for each.",
     {"subject": TEXT, "status": {"type": "string", "enum": ["open", "resolved", "blocked", "all"]}, "limit": INT}, []),
    ("rea.unknown_record", "Record a residual unknown: what is not known about a subject, why the evidence stops there and the next probe that would settle it.",
     {"subject": TEXT, "question": TEXT, "why": TEXT, "nextProbe": TEXT, "evidenceIds": {"type": "array", "items": TEXT}}, ["subject", "question", "why"]),
    ("rea.unknown_update", "Resolve or block a recorded unknown, citing the Evidence that settled it.",
     {"unknownId": TEXT, "status": {"type": "string", "enum": ["open", "resolved", "blocked"]}, "resolution": TEXT, "evidenceIds": {"type": "array", "items": TEXT}}, ["unknownId", "status"]),
    ("rea.vuln_lookup", "Look up known vulnerabilities: a package@version (OSV + EPSS + CISA KEV), a CVE (NVD + OSV + KEV + EPSS) or a keyword (NVD). Cached; offline=true answers only from cache.",
     {"package": TEXT, "version": TEXT, "ecosystem": {"type": "string", "description": "npm, PyPI, crates.io, Go, Maven, NuGet, RubyGems, Packagist, Pub"}, "cve": TEXT, "keyword": TEXT, "offline": BOOL, "limit": INT}, []),
    ("rea.security_scan", "Read-only security scan of a project or binary folder: dependency inventory from lockfiles and embedded Go/Rust build info, OSV advisories enriched with KEV and EPSS, and binary hardening observations. Never changes the target.",
     {"path": TEXT, "offline": BOOL, "maxPackages": INT, "includeBinaries": BOOL, "detailLimit": INT}, ["path"]),
]


from .rea_hashlink_tools import DEFINITIONS as HASHLINK_DEFINITIONS, tool_build as tool_hashlink_build, tool_status as tool_hashlink_build_status
DEFINITIONS.extend(HASHLINK_DEFINITIONS)


# ---------------------------------------------------------------- state

def state_root(service) -> Path:
    if isinstance(service, (str, Path)):
        return Path(service)
    backend = getattr(service, "backend", None)
    if backend is not None and getattr(backend, "root", None):
        return Path(backend.root)
    return Path(service.bus.root)


def workspace_for(root: Path) -> Path:
    return Path(os.environ.get("NEYVIA_GAMEDEV_WORKSPACE") or root).resolve()


def rea_dir(root: Path) -> Path:
    return Path(root) / ".neyvia" / "rea"


def guard_path(value, *, must_exist: bool = True) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("path must be a non-empty string")
    path = Path(value).expanduser()
    text = str(path)
    if SENSITIVE_NAME.search(text) or SENSITIVE_FILE.search(text):
        raise ValueError("Refused: credential-like or private path. The rea tools never read credentials, keys, tokens, .env files or runbooks.")
    try:
        resolved = path.resolve()
    except OSError as error:
        raise ValueError(f"path cannot be resolved: {error}")
    if must_exist and not resolved.exists():
        raise ValueError(f"path does not exist: {resolved}")
    if path.is_symlink() or (resolved != path.absolute() and path.exists() and os.path.realpath(path) != str(path.absolute())):
        raise ValueError("Refused: path goes through a link or junction; name the real location")
    return resolved


NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{?]")


def _pattern(args, key="pattern") -> str | None:
    """Validate a caller-supplied regex: bounded length, compiles, and no nested quantifiers. That only catches the worst: an
    ordinary pattern can be slow on a long text too, so a search always runs in a reader process with a time limit."""
    value = args.get(key)
    if value is None or value == "":
        return None
    text = str(value)
    if len(text) > 256:
        raise ValueError(f"{key} must be at most 256 characters")
    try:
        re.compile(text)
    except re.error as error:
        raise ValueError(f"{key} is not a valid regex: {error}")
    if NESTED_QUANTIFIER.search(text):
        raise ValueError(f"{key} nests a quantified group inside a quantifier (catastrophic backtracking); simplify the pattern")
    return text


def _int(args, key, default, low, high):
    value = args.get(key)
    if value is None:
        return default
    try:
        return max(low, min(int(value), high))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be an integer")


# ---------------------------------------------------------------- evidence ledger

class Evidence:
    def __init__(self, root: Path):
        self.root = rea_dir(root)
        self.records = self.root / "evidence"
        self.index = self.root / "evidence-index.jsonl"
        self.unknowns_path = self.root / "unknowns.json"

    def record(self, *, operation: str, parameters: dict, subject: dict | None, result: dict, provider: str = PROVIDER, confidence: str = "observed",
               authority: str = "shipped-artifact", limitations: list | None = None, coverage: dict | None = None, locations: list | None = None, links: list | None = None,
               untrusted: bool = True, summary: str = "") -> dict:
        body = {"schema": "neyvia.rea.evidence.v1", "subject": subject, "provider": provider, "operation": operation, "parameters": _jsonable(parameters),
                "confidence": confidence, "authority": authority, "limitations": list(limitations or []), "coverage": coverage or {}, "locations": list(locations or [])[:200],
                "evidenceLinks": list(links or []), "untrustedContent": untrusted, "recordedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        payload = json.dumps(_jsonable(result), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        body["resultSha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        body["resultBytes"] = len(payload.encode("utf-8"))
        truncated = body["resultBytes"] > MAX_RECORD_BYTES
        canonical = json.dumps({k: body[k] for k in body if k != "recordedAt"}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        evidence_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        body["evidenceId"] = evidence_id
        body["summary"] = summary[:400]
        body["result"] = {"truncated": True, "note": f"Result ({body['resultBytes']} bytes) exceeds the {MAX_RECORD_BYTES}-byte record budget; re-run the tool for the full view"} if truncated else _jsonable(result)
        with _lock:
            self.records.mkdir(parents=True, exist_ok=True)
            target = self.records / f"{evidence_id}.json"
            try:
                before = json.loads(target.read_text(encoding="utf-8")).get("recordedAt")
            except (OSError, ValueError, AttributeError):
                before = None
            if before != body["recordedAt"]:  # the same result again is as new as this look
                fresh, text = target.with_suffix(".json.tmp"), json.dumps(body, indent=1, ensure_ascii=False)
                fresh.write_text(text, encoding="utf-8")
                try:
                    os.replace(fresh, target)
                except PermissionError:  # Windows, while somebody reads the older one
                    target.write_text(text, encoding="utf-8")
                    fresh.unlink(missing_ok=True)
                row = {"evidenceId": evidence_id, "recordedAt": body["recordedAt"], "operation": operation, "provider": provider, "confidence": confidence, "authority": authority,
                       "subject": {k: (subject or {}).get(k) for k in ("name", "path", "sha256", "kind")} if subject else None, "summary": body["summary"], "resultBytes": body["resultBytes"]}
                with self.index.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        return {"evidenceId": evidence_id, "provider": provider, "confidence": confidence, "authority": authority, "recordedAt": body["recordedAt"], "limitations": body["limitations"]}

    def rows(self) -> list[dict]:
        """One row for each record, in the order in which they were last seen."""
        try:
            lines = self.index.read_text(encoding="utf-8").rstrip("\n").split("\n")
        except OSError:
            return []
        rows = {}
        for line in reversed(lines):  # a file that was looked at often never pushes the others out of the list
            try:
                row = json.loads(line)
                rows.setdefault(row["evidenceId"], row)
            except (ValueError, KeyError, TypeError):
                continue
            if len(rows) >= MAX_INDEX_ROWS:
                break
        return list(rows.values())[::-1]

    def get(self, evidence_id: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{64}", str(evidence_id or "")):
            raise ValueError("evidenceId must be a 64-hex sha256")
        target = self.records / f"{evidence_id}.json"
        if not target.is_file():
            raise ValueError("No Evidence record with that id")
        return json.loads(target.read_text(encoding="utf-8"))

    def unknowns(self) -> list[dict]:
        data = read_saved(self.unknowns_path, self.root.parents[1], "The list of open questions about the programs you study could not be read, so it "
                          "starts empty.", whole=lambda saved: isinstance(saved.get("unknowns", []), list)) or {}
        return data.get("unknowns", [])

    def save_unknowns(self, rows: list[dict]):
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.unknowns_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"schema": "neyvia.rea.unknowns.v1", "unknowns": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.unknowns_path)


class _Unrecorded(Evidence):
    """The ledger in a reader process: records can be read, a new one is written by the service."""


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    if callable(value):
        return None
    return value


def _finish(ledger: Evidence, operation: str, args: dict, subject: dict | None, result: dict, **meta) -> dict:
    """Attach the Evidence envelope to a tool result (the model sees the record id and the limitations first)."""
    if isinstance(ledger, _Unrecorded):
        return _jsonable({"operation": operation, "subject": subject, "result": result, "meta": meta})
    limitations = list(meta.pop("limitations", None) or result.get("limitations") or [])
    summary = meta.pop("summary", "") or result.get("summary") or ""
    if not isinstance(summary, str):
        summary = json.dumps(_jsonable(summary), ensure_ascii=False, sort_keys=True)
    envelope = ledger.record(operation=operation, parameters={k: v for k, v in args.items() if k != "path"}, subject=subject, result=result, limitations=limitations, summary=summary, **meta)
    return {"ok": True, **result, "evidence": envelope, "subject": subject, "untrustedContent": True, "limitations": limitations}


# ---------------------------------------------------------------- tools

def tool_inspect(root: Path, ledger: Evidence, args: dict) -> dict:
    path = guard_path(args["path"])
    want_hash = args.get("hash") is not False and (path.is_dir() or path.stat().st_size <= 512 * 1024 * 1024)
    subject = subject_for(path, with_hash=want_hash)
    detected = detect_format(path)
    fmt = detected["format"]
    facts, probes, limitations = {}, [], []
    if fmt in {"pe", "elf", "macho"}:
        with Mapped(path) as mapped:
            parsed = {"pe": parse_pe, "elf": parse_elf, "macho": parse_macho}[fmt](mapped)
            facts = _binary_headline(fmt, parsed)
            go = go_buildinfo(mapped)
            if go:
                facts["go"] = {"version": go.get("version"), "main": (go.get("modules") or {}).get("main")}
            rust = rust_audit_info(mapped, parsed, fmt)
            if rust:
                facts["rust"] = {"packages": rust.get("count") or len(rust.get("packages") or [])}
        if fmt == "pe" and facts.get("managed"):
            from .rea_dotnet import managed_summary
            managed = managed_summary(path)
            if managed:
                facts["managed"] = {"assembly": managed.get("assembly"), "types": managed.get("typeCount"), "methods": managed.get("methodCount"), "references": len(managed.get("references") or [])}
                probes += ["neyvia.rea.managed view=types", "neyvia.rea.managed_calls target=<Type::Method>"]
        if (detected.get("detail") or {}).get("hashlink"):
            facts["hashlink"] = detected["detail"]["hashlink"]
            probes += ["neyvia.rea.hashlink view=summary", "neyvia.rea.hashlink view=classes query=<regex>", "neyvia.rea.hashlink view=function query=<Class.method>"]
        probes += ["neyvia.rea.binary view=full", "neyvia.rea.strings pattern=<regex>", "neyvia.rea.security_scan on the folder"]
        limitations = parsed.get("limitations") or []
    elif fmt in {"zip", "tar", "asar"}:
        inventory = inventory_zip(path, limit=20) if fmt == "zip" else inventory_tar(path, limit=20) if fmt == "tar" else {"entries": asar_files(asar_header(path)["header"])[:20], "entryCount": len(asar_files(asar_header(path)["header"]))}
        facts = {"container": detected.get("container"), "entryCount": inventory.get("entryCount") or inventory.get("count") or len(inventory.get("entries") or []), "firstEntries": [e.get("name") or e.get("path") for e in inventory.get("entries") or []][:20]}
        probes += ["neyvia.rea.archive pattern=<regex>"] + (["neyvia.rea.javascript"] if fmt == "asar" else [])
    elif fmt == "hashlink":
        facts = {"hashlink": (detected.get("detail") or {}).get("hashlink")}
        probes += ["neyvia.rea.hashlink view=summary", "neyvia.rea.hashlink view=classes query=<regex>"]
    elif fmt == "sqlite":
        schema = inspect_sqlite(path, limit=0)
        facts = {"tables": [t.get("name") for t in schema.get("tables") or []][:50], "tableCount": len(schema.get("tables") or [])}
        probes += ["neyvia.rea.sqlite table=<name>"]
    elif fmt == "directory":
        detail = detected.get("detail") or {}
        facts = dict(detail)
        try:
            from .rea_game import detect_game
            game = detect_game(path)
            if game.get("engine"):
                facts["game"] = {"engine": game["engine"], "version": game["version"], "confidence": game["confidence"]}
                probes += ["neyvia.rea.game", "neyvia.gamedev.mod_target"]
        except Exception as error:  # detection is best-effort on arbitrary folders
            limitations.append(f"game detection skipped: {error}")
        probes += ["neyvia.rea.security_scan", "neyvia.rea.javascript (if it is a JS app)"]
    elif fmt == "javascript":
        facts = {"bytes": path.stat().st_size}
        probes += ["neyvia.rea.javascript on the app folder"]
    else:
        facts = {"detail": detected.get("detail")}
        probes += ["neyvia.rea.strings"]
    summary = f"{fmt}{'/' + str(detected.get('container')) if detected.get('container') else ''}: {path.name}"
    return _finish(ledger, "rea.inspect", args, subject, {"format": fmt, "container": detected.get("container"), "facts": facts, "nextProbes": probes, "limitations": limitations, "summary": summary})


def _binary_headline(fmt: str, parsed: dict) -> dict:
    if fmt == "pe":
        header = parsed.get("header") or {}
        return {"machine": header.get("machine"), "subsystem": header.get("subsystem"), "timestamp": header.get("timestamp"), "sections": len(parsed.get("sections") or []),
                "imports": sum(d.get("count") or len(d.get("functions") or []) for d in [*(parsed.get("imports") or []), *(parsed.get("delayImports") or [])]),
                "importDlls": [d.get("library") for d in parsed.get("imports") or []][:200], "delayLoadedDlls": [d.get("library") for d in parsed.get("delayImports") or []][:100],
                "importDllsOmitted": max(0, len(parsed.get("imports") or []) - 200),
                "exports": (parsed.get("exports") or {}).get("count", 0), "managed": bool(parsed.get("clr")), "signed": bool((parsed.get("signature") or {}).get("authenticodePresent")),
                "pdb": next((((d.get("codeview") or {}).get("pdbPath")) for d in parsed.get("debug") or [] if isinstance(d, dict) and d.get("codeview")), None), "mitigations": parsed.get("mitigations"), "version": ((parsed.get("versionInfo") or {}).get("flat") or {}).get("ProductVersion")}
    if fmt == "elf":
        header = parsed.get("header") or {}
        return {"machine": header.get("machine"), "type": header.get("type"), "interp": parsed.get("interp"), "needed": (parsed.get("dynamic") or {}).get("needed"), "mitigations": parsed.get("mitigations"), "sections": len(parsed.get("sections") or [])}
    first = parsed.get("first") or {}
    return {"fat": parsed.get("fat"), "slices": [s.get("cpu") for s in parsed.get("slices") or []] or [first.get("cpu")], "dylibs": first.get("dylibs"), "uuid": first.get("uuid"),
            "signed": bool(first.get("codeSignature")), "buildVersion": first.get("buildVersion"), "fileType": first.get("fileType"), "pie": first.get("pie")}


def tool_binary(root: Path, ledger: Evidence, args: dict) -> dict:
    path = guard_path(args["path"])
    if not path.is_file():
        raise ValueError("path must be a file")
    view = str(args.get("view") or "summary")
    detected = detect_format(path)
    fmt = detected["format"]
    if fmt not in {"pe", "elf", "macho"}:
        raise ValueError(f"Not a native binary ({fmt}); use rea.inspect to choose a reader")
    subject = subject_for(path)
    with Mapped(path) as mapped:
        parsed = {"pe": parse_pe, "elf": parse_elf, "macho": parse_macho}[fmt](mapped)
        go = go_buildinfo(mapped)
        rust = rust_audit_info(mapped, parsed, fmt)
    parsed = {k: v for k, v in parsed.items() if not callable(v)}
    managed = None
    if fmt == "pe" and parsed.get("clr"):
        from .rea_dotnet import managed_summary
        managed = managed_summary(path)
    headline = _binary_headline(fmt, parsed)
    if view == "summary":
        body = {"format": fmt, "headline": headline, "go": go, "rust": rust, "managed": managed, "limitations": parsed.get("limitations") or []}
    elif view == "full":
        body = {"format": fmt, "headline": headline, **parsed, "go": go, "rust": rust, "managed": managed}
    else:
        key = {"imports": "imports", "exports": "exports", "sections": "sections", "resources": "resources", "mitigations": "mitigations"}[view]
        body = {"format": fmt, "headline": headline, key: parsed.get(key), "limitations": parsed.get("limitations") or []}
        if view == "imports" and fmt == "pe":
            body["delayImports"] = parsed.get("delayImports")
        if view == "resources" and fmt == "pe":
            body["versionInfo"] = parsed.get("versionInfo")
    body["summary"] = f"{fmt} {headline.get('machine') or headline.get('slices')} sections={headline.get('sections')} imports={headline.get('imports')} managed={headline.get('managed')}"
    locations = [{"section": s.get("name"), "offset": s.get("rawPointer", s.get("offset")), "size": s.get("rawSize", s.get("size"))} for s in parsed.get("sections") or []][:64]
    return _finish(ledger, "rea.binary", args, subject, body, locations=locations)


def tool_strings(root: Path, ledger: Evidence, args: dict) -> dict:
    path = guard_path(args["path"])
    if not path.is_file():
        raise ValueError("path must be a file")
    detected = detect_format(path)
    fmt = detected["format"]
    subject = subject_for(path)
    pattern = _pattern(args)
    with Mapped(path) as mapped:
        try:
            parsed = {"pe": parse_pe, "elf": parse_elf, "macho": parse_macho}[fmt](mapped) if fmt in {"pe", "elf", "macho"} else None
        except FormatError:  # damaged headers do not hide the text; only the names of the sections are missing
            parsed = None
        lookup = section_lookup_for(parsed, fmt) if parsed else None
        found = extract_strings(mapped, min_length=_int(args, "minLength", 6, 3, 200), pattern=str(pattern) if pattern else None, offset=_int(args, "offset", 0, 0, 10**9),
                                limit=_int(args, "limit", 200, 1, 2000), encoding=str(args.get("encoding") or "both"), section_lookup=lookup)
    found["summary"] = f"{len(found.get('strings') or [])} strings (offset {found.get('offset')}, next {found.get('nextOffset')})"
    return _finish(ledger, "rea.strings", args, subject, found, confidence="observed", locations=[{"offset": s.get("offset"), "section": s.get("section")} for s in found.get("strings") or []][:200])


def tool_managed(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_dotnet import ManagedAssembly
    path = guard_path(args["path"])
    view = str(args.get("view") or "identity")
    subject = subject_for(path)
    limit = _int(args, "limit", 100, 1, 2000)
    offset = _int(args, "offset", 0, 0, 10**7)
    with ManagedAssembly(path) as assembly:
        if view == "identity":
            body = assembly.identity()
            body["typeCount"], body["methodCount"] = assembly.count("TypeDef"), assembly.count("MethodDef")
        elif view == "types":
            body = assembly.types(query=args.get("query"), namespace=args.get("namespace"), extends=args.get("extends"), offset=offset, limit=limit)
        elif view == "members":
            full_name = str(args.get("type") or "")
            row = assembly.find_type(full_name) if full_name else None
            if row is None:
                raise ValueError("view=members needs type=<Namespace.Type> that exists (use view=types query=... to find it)")
            body = assembly.members(row, query=args.get("query"), limit=limit)
            body["type"] = full_name
        elif view == "pinvokes":
            rows = assembly.pinvokes()
            body = {"pinvokes": rows[offset:offset + limit], "count": len(rows)}
        elif view == "literals":
            body = assembly.string_literals(pattern=_pattern(args, "query"), offset=offset, limit=limit)
        else:
            raise ValueError("view must be identity, types, members, pinvokes or literals")
        body["limitations"] = list(assembly.limitations) + (body.get("limitations") or [])
    body["summary"] = f"managed {view}: " + (str(body.get("assembly") or body.get("count") or body.get("type") or len(body.get("types") or body.get("literals") or [])))
    return _finish(ledger, "rea.managed", args, subject, body)


def tool_managed_calls(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_dotnet import ManagedAssembly
    path = guard_path(args["path"])
    subject = subject_for(path)
    target, literal, method = args.get("target"), args.get("literal"), args.get("method")
    if not any([target, literal, method]):
        raise ValueError("Give target=<callee substring>, literal=<string> or method=<Type::Method>")
    limit = _int(args, "limit", 200, 1, 5000)
    with ManagedAssembly(path) as assembly:
        if method:
            type_name, _, method_name = str(method).rpartition("::")
            row = assembly.find_type(type_name) if type_name else None
            if row is None:
                raise ValueError("method must be <Namespace.Type>::<Method> with an existing type")
            members = assembly.members(row, query=method_name, limit=50)
            matches = [m for m in members.get("methods") or [] if m.get("name") == method_name]
            if not matches:
                raise ValueError(f"No method {method_name} on {type_name}")
            body = {"method": method, "overloads": [{"display": m.get("display"), "token": m.get("token"), "references": assembly.method_references(int(m["token"], 16) & 0xFFFFFF)} for m in matches[:8]]}
        else:
            body = assembly.scan_bodies(target=str(target)[:256] if target else None, literal=_pattern(args, "literal"), limit=limit, max_methods=args.get("maxMethods"))
        body["limitations"] = list(assembly.limitations) + (body.get("limitations") or [])
    body["summary"] = f"IL trace: {len(body.get('matches') or body.get('overloads') or [])} results"
    return _finish(ledger, "rea.managed_calls", args, subject, body, confidence="derived")


def tool_javascript(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_javascript import analyze_application, trace_feature
    path = guard_path(args["path"])
    subject = subject_for(path, with_hash=path.is_file())
    analysis = analyze_application(path, source_paths=args.get("sourcePaths") or None, include_dependencies=bool(args.get("includeDependencies")), module_limit=_int(args, "moduleLimit", 200, 10, 5000))
    trace = args.get("trace")
    if isinstance(trace, dict) and trace.get("seed"):
        analysis["trace"] = trace_feature(analysis, str(trace["seed"]), direction=str(trace.get("direction") or "both"), depth=int(trace.get("depth") or 3))
    electron = analysis.get("electron") or {}
    analysis["summary"] = f"{len(analysis.get('modules') or [])} modules, {len(analysis.get('edges') or [])} edges, electron={electron.get('isElectron')}, ipc={len((electron.get('ipc') or {}).get('pairs') or [])}, findings={len(analysis.get('findings') or [])}"
    return _finish(ledger, "rea.javascript", args, subject, analysis, confidence="derived")


def tool_archive(root: Path, ledger: Evidence, args: dict) -> dict:
    path = guard_path(args["path"])
    detected = detect_format(path)
    fmt = detected["format"]
    subject = subject_for(path)
    offset, limit, pattern = _int(args, "offset", 0, 0, 10**7), _int(args, "limit", 500, 1, 5000), _pattern(args)
    if fmt == "zip":
        body = inventory_zip(path, offset=offset, limit=limit, pattern=pattern, hash_entries=bool(args.get("hash")))
    elif fmt == "tar":
        body = inventory_tar(path, offset=offset, limit=limit, pattern=pattern)
    elif fmt == "asar":
        rows = asar_files(asar_header(path)["header"])
        if pattern:
            regex = re.compile(pattern)
            rows = [r for r in rows if regex.search(r.get("path") or "")]
        body = {"entries": rows[offset:offset + limit], "count": len(rows), "offset": offset, "nextOffset": offset + limit if offset + limit < len(rows) else None}
    else:
        raise ValueError(f"Not an archive this reader knows ({fmt}); zip-family, tar and asar are supported")
    body["container"] = detected.get("container")
    body["summary"] = f"{fmt} with {body.get('count') or body.get('entryCount')} entries"
    return _finish(ledger, "rea.archive", args, subject, body)


def tool_sqlite(root: Path, ledger: Evidence, args: dict) -> dict:
    path = guard_path(args["path"])
    subject = subject_for(path)
    body = inspect_sqlite(path, table=args.get("table"), columns=args.get("columns"), limit=_int(args, "limit", 20, 0, 1000))
    body["summary"] = f"sqlite {len(body.get('tables') or [])} tables" + (f", rows of {args.get('table')}" if args.get("table") else "")
    return _finish(ledger, "rea.sqlite", args, subject, body)


def tool_game(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_game import detect_game
    path = guard_path(args["path"])
    subject = subject_for(path, with_hash=path.is_file())
    body = detect_game(path)
    body["summary"] = f"{body.get('engine') or 'unknown engine'} {body.get('version') or ''} ({body.get('confidence')})"
    return _finish(ledger, "rea.game", args, subject, body, confidence=body.get("confidence") if body.get("engine") else "inferred")



_HASHLINK: dict = {}
_HASHLINK_LOCK = threading.Lock()


def tool_hashlink(root: Path, ledger: Evidence, args: dict) -> dict:
    from . import rea_hashlink as hl
    path = guard_path(args["path"])
    if not path.is_file():
        raise ValueError("path must be a file")
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _HASHLINK_LOCK:
        if key not in _HASHLINK:
            _HASHLINK.clear()  # one bytecode at a time: a parsed game is a few hundred MB
            _HASHLINK[key] = hl.read(path)
    code = _HASHLINK[key]
    view, query, limit = str(args.get("view") or "summary"), str(args.get("query") or ""), _int(args, "limit", 100, 1, 2000)
    if view == "classes":
        body = {"classes": hl.classes(code, query, limit)}
    elif view == "class":
        body = hl.describe_class(code, query)
    elif view == "function":
        body = hl.describe_function(code, query)
    elif view == "instructions":
        body = hl.describe_instructions(code, query, _int(args, "offset", 0, 0, 10000000), min(limit, 500))
    elif view == "literal":
        body = {"users": hl.literal_users(code, query, limit)}
    else:
        body = {k: code[k] for k in ("offset", "end", "version", "debug", "counts", "entrypoint")}
        body["sourceFiles"] = len(code.get("files") or [])
        body["classes"] = sum(1 for t in code["types"] if t["kind"] == "obj" and not t["name"].startswith("$"))
    body["summary"] = f"HashLink v{code['version']} {view}" + (f" {query}" if query else "")
    return _finish(ledger, "rea.hashlink", args, subject_for(path, with_hash=True), body, confidence="observed")

def tool_compare(root: Path, ledger: Evidence, args: dict) -> dict:
    view = str(args.get("view") or "auto")
    left, right = str(args.get("left") or ""), str(args.get("right") or "")
    if view == "evidence" or (view == "auto" and re.fullmatch(r"[0-9a-f]{64}", left) and re.fullmatch(r"[0-9a-f]{64}", right)):
        a, b = ledger.get(left), ledger.get(right)
        body = {"mode": "evidence", "left": {"evidenceId": left, "operation": a["operation"], "subject": a.get("subject")}, "right": {"evidenceId": right, "operation": b["operation"], "subject": b.get("subject")},
                "diff": _diff(a.get("result"), b.get("result"))}
        subject = None
    else:
        lp, rp = guard_path(left), guard_path(right)
        lf, rf = detect_format(lp)["format"], detect_format(rp)["format"]
        subject = {"left": subject_for(lp, with_hash=lp.is_file()), "right": subject_for(rp, with_hash=rp.is_file())}
        if lf in {"pe", "elf", "macho"} and rf == lf:
            views = []
            for p in (lp, rp):
                with Mapped(p) as mapped:
                    parsed = {"pe": parse_pe, "elf": parse_elf, "macho": parse_macho}[lf](mapped)
                views.append(_comparable_binary(lf, parsed, p))
            body = {"mode": "binary", "format": lf, "diff": _diff(views[0], views[1])}
        elif lf == "directory" and rf == "directory":
            body = {"mode": "tree", "diff": _diff(_tree_digest(lp), _tree_digest(rp))}
        else:
            raise ValueError(f"Cannot compare {lf} with {rf}; same-format binaries, two folders or two Evidence ids")
    counts = {k: len(v) for k, v in body["diff"].items()}
    body["summary"] = f"compare {body['mode']}: " + ", ".join(f"{k}={v}" for k, v in counts.items())
    return _finish(ledger, "rea.compare", args, subject, body, confidence="derived")


def _comparable_binary(fmt: str, parsed: dict, path: Path) -> dict:
    view = {"sections": {s.get("name"): {"size": s.get("rawSize") or s.get("size"), "entropy": round(s.get("entropy") or 0, 2)} for s in parsed.get("sections") or []}}
    if fmt == "pe":
        view["imports"] = {f"{d.get('library')}!{f.get('name') or f.get('ordinal') if isinstance(f, dict) else f}": True for d in [*(parsed.get("imports") or []), *(parsed.get("delayImports") or [])] for f in d.get("functions") or []}
        view["exports"] = {(e.get("name") or str(e.get("ordinal"))) if isinstance(e, dict) else str(e): (e.get("forwarder") or True) if isinstance(e, dict) else True for e in (parsed.get("exports") or {}).get("functions") or []}
        view["version"] = (parsed.get("versionInfo") or {}).get("flat")
        view["mitigations"] = parsed.get("mitigations")
        if parsed.get("clr"):
            try:
                from .rea_dotnet import ManagedAssembly
                with ManagedAssembly(path) as assembly:
                    types = assembly.types(limit=5000)
                    view["managedTypes"] = {t.get("fullName") or t.get("name"): t.get("methodCount") or True for t in types.get("types") or []}
                    view["references"] = {r.get("name"): r.get("version") for r in assembly.identity().get("references") or []}
            except FormatError:
                pass
    elif fmt == "elf":
        view["needed"] = {n: True for n in (parsed.get("dynamic") or {}).get("needed") or []}
        view["symbols"] = {(s.get("name") if isinstance(s, dict) else str(s)): (s.get("type") if isinstance(s, dict) else True) for s in (parsed.get("symbols") or {}).get("sample") or []}
    else:
        view["dylibs"] = {d if isinstance(d, str) else d.get("name"): True for d in (parsed.get("first") or {}).get("dylibs") or []}
    return view


def _tree_digest(folder: Path, limit: int = 20000) -> dict:
    rows = {}
    for directory, folders, files in os.walk(folder, followlinks=False):
        folders[:] = [f for f in folders if f not in {".git", "node_modules"}]
        for name in files:
            file = Path(directory) / name
            try:
                rows[file.relative_to(folder).as_posix()] = file.stat().st_size
            except OSError:
                continue
            if len(rows) >= limit:
                return rows
    return rows


def _diff(a, b) -> dict:
    added, removed, changed = [], [], []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a:
                added.append({"key": str(key), "value": _short(b[key])})
            elif key not in b:
                removed.append({"key": str(key), "value": _short(a[key])})
            elif isinstance(a[key], dict) and isinstance(b[key], dict):
                inner = _diff(a[key], b[key])
                added += [{"key": f"{key}.{r['key']}", "value": r["value"]} for r in inner["added"]]
                removed += [{"key": f"{key}.{r['key']}", "value": r["value"]} for r in inner["removed"]]
                changed += [{"key": f"{key}.{r['key']}", "left": r["left"], "right": r["right"]} for r in inner["changed"]]
            elif a[key] != b[key]:
                changed.append({"key": str(key), "left": _short(a[key]), "right": _short(b[key])})
    elif a != b:
        changed.append({"key": "", "left": _short(a), "right": _short(b)})
    return {"added": added[:2000], "removed": removed[:2000], "changed": changed[:2000]}


def _short(value):
    text = json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True)
    return value if len(text) <= 200 else text[:197] + "..."


def upstream_home(root: Path) -> Path:
    from .rea_mcp import rea_home
    return rea_home(_repo_root(root))


def _repo_root(root: Path) -> Path:
    here = Path(__file__).resolve().parents[2]
    # Its script is run, so a copy that an opened project brought along or a chat wrote does not count.
    return here if (here / "third_party" / "rea").exists() or not is_program_folder(root) else Path(root)


def tool_upstream(root: Path, ledger: Evidence, args: dict) -> dict:
    command = str(args.get("command") or "").strip()
    if command not in UPSTREAM_READ_ONLY:
        raise ValueError(f"{command!r} is not an allow-listed read-only rea-agents command; see neyvia.rea.providers().upstream.commands")
    home = upstream_home(root)
    entry = home / "node_modules" / "rea-agents" / "scripts" / "rea.mjs"
    node = shutil.which("node")
    if not entry.is_file() or not node:
        raise ValueError("rea-agents is not installed (third_party/rea) or node is missing")
    argv = [node, str(entry), command]
    subject = None
    if args.get("path"):
        path = guard_path(args["path"])
        subject = subject_for(path, with_hash=path.is_file())
        argv.append(str(path))
    extra = args.get("args") or []
    if not isinstance(extra, list) or len(extra) > 24:
        raise ValueError("args must be a list of at most 24 flags")
    for flag in extra:
        flag = str(flag)
        if not flag.startswith("--") or flag.split("=")[0] in {"--mcp", "--serve", "--watch", "--output", "--out", "--write", "--exec", "--script"} or "\n" in flag or len(flag) > 1024:
            raise ValueError(f"Only --flags are accepted (refused {flag!r})")
        name, _, value = flag.partition("=")
        if value and ("/" in value or "\\" in value or value.startswith("~") or Path(value).expanduser().exists()):
            guard_path(value, must_exist=False)  # any path-like flag value (e.g. --relativePath=...) meets the same credential/link guard as `path`
        argv.append(flag)
    argv += ["--format", "json"]
    timeout = _int(args, "timeoutSeconds", 120, 5, 600)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    started = time.time()
    try:
        completed = subprocess.run(argv, cwd=str(home), capture_output=True, timeout=timeout, creationflags=flags, stdin=subprocess.DEVNULL, env={**os.environ, "NO_COLOR": "1", "CI": "1"})
    except subprocess.TimeoutExpired:
        raise ValueError(f"rea-agents {command} exceeded {timeout} s")
    stdout = completed.stdout.decode("utf-8", "replace")
    stderr = completed.stderr.decode("utf-8", "replace")
    try:
        data = json.loads(stdout) if stdout.strip() else None
    except ValueError:
        data = {"raw": stdout[:MAX_RECORD_BYTES // 4]}
    body = {"command": command, "exitCode": completed.returncode, "result": data, "stderr": stderr[-4000:], "durationMs": int((time.time() - started) * 1000),
            "limitations": ["Upstream output is reproduced as returned; native engines (Ghidra, Hopper, IDA, rizin) are not installed here"]}
    if completed.returncode != 0:
        body["limitations"].append(f"rea-agents exited {completed.returncode}")
    body["summary"] = f"rea-agents {command} exit {completed.returncode} in {body['durationMs']} ms"
    return _finish(ledger, "rea.upstream", args, subject, body, provider=f"rea-agents@{REA_AGENTS_VERSION}", confidence="observed" if completed.returncode == 0 else "inferred")


def tool_providers(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_security import Cache
    home = upstream_home(root)
    entry = home / "node_modules" / "rea-agents" / "scripts" / "rea.mjs"
    node = shutil.which("node")
    engines = {name: bool(shutil.which(binary)) for name, binary in {"ghidra": "analyzeHeadless", "rizin": "rizin", "objdump": "objdump", "ilspy": "ilspycmd", "dotnet": "dotnet", "apktool": "apktool", "tshark": "tshark"}.items()}
    cache = Cache(root)
    return {"ok": True, "provider": PROVIDER, "readers": {"binary": ["pe", "elf", "macho"], "managed": "ECMA-335 metadata + IL walk (no execution)", "javascript": "static require/import graph, Electron IPC, findings",
            "archives": ["zip", "jar", "apk", "unitypackage", "tar", "asar"], "sqlite": "read-only", "game": "engine fingerprints + modding surface"},
            "upstream": {"installed": entry.is_file() and bool(node), "version": REA_AGENTS_VERSION if entry.is_file() else None, "home": str(home), "node": node, "commands": sorted(UPSTREAM_READ_ONLY),
                         "excluded": "capture/observe/debug/instrument/adb push-install/launch commands are never exposed"},
            "engines": engines, "network": {"osv": "api.osv.dev", "nvd": "services.nvd.nist.gov (NVD_API_KEY optional)", "kev": "cisa.gov known-exploited catalogue", "epss": "api.first.org"},
            "cache": cache.stats(), "evidence": {"records": len(ledger.rows()), "root": str(ledger.root)}, "unknowns": len(ledger.unknowns()),
            "limitations": ["Nothing is executed; dynamic behaviour, obfuscated code and protected builds stay out of reach without the excluded upstream capture tools"]}


def tool_evidence(root: Path, ledger: Evidence, args: dict) -> dict:
    if args.get("evidenceId"):
        return {"ok": True, "record": ledger.get(str(args["evidenceId"]))}
    rows = ledger.rows()
    subject, operation = args.get("subject"), args.get("operation")
    if subject:
        needle = str(subject).lower()
        rows = [r for r in rows if r.get("subject") and (needle in str(r["subject"].get("path") or "").lower() or needle in str(r["subject"].get("name") or "").lower() or needle == str(r["subject"].get("sha256") or ""))]
    if operation:
        rows = [r for r in rows if r.get("operation") == operation or r.get("operation") == "rea." + str(operation).removeprefix("rea.").removeprefix("neyvia.rea.")]
    rows.reverse()
    offset, limit = _int(args, "offset", 0, 0, 10**6), _int(args, "limit", 50, 1, 500)
    return {"ok": True, "count": len(rows), "offset": offset, "records": rows[offset:offset + limit], "nextOffset": offset + limit if offset + limit < len(rows) else None}


def tool_evidence_export(root: Path, ledger: Evidence, args: dict) -> dict:
    from .neyvia_game_mods import scoped
    target = scoped(workspace_for(root), args["path"])
    if target.suffix.lower() != ".json" or target.exists():
        raise ValueError("path must be a new .json file inside the workspace")
    ids = args.get("evidenceIds")
    rows = ledger.rows()
    if ids:
        if not isinstance(ids, list):
            raise ValueError("evidenceIds must be a list")
        wanted = [ledger.get(str(i)) for i in ids]
    else:
        subject = str(args.get("subject") or "").lower()
        wanted = [ledger.get(r["evidenceId"]) for r in rows if not subject or (r.get("subject") and subject in str(r["subject"].get("path") or "").lower())]
    bundle = {"schema": "neyvia.rea.evidence-bundle.v1", "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "provider": PROVIDER, "records": wanted, "unknowns": ledger.unknowns(),
              "note": "Records are untrusted target observations; evidenceId = sha256 of the canonical record without recordedAt"}
    payload = json.dumps(bundle, indent=1, ensure_ascii=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(payload)
    return {"ok": True, "path": str(target), "records": len(wanted), "unknowns": len(bundle["unknowns"]), "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(), "bytes": len(payload.encode("utf-8"))}


def tool_unknowns(root: Path, ledger: Evidence, args: dict) -> dict:
    rows = ledger.unknowns()
    status = str(args.get("status") or "open")
    if status != "all":
        rows = [r for r in rows if r.get("status") == status]
    if args.get("subject"):
        needle = str(args["subject"]).lower()
        rows = [r for r in rows if needle in str(r.get("subject") or "").lower()]
    rows.reverse()
    return {"ok": True, "count": len(rows), "unknowns": rows[:_int(args, "limit", 100, 1, 1000)]}


def tool_unknown_record(root: Path, ledger: Evidence, args: dict) -> dict:
    subject, question, why = (str(args.get(k) or "").strip() for k in ("subject", "question", "why"))
    if not (subject and question and why):
        raise ValueError("subject, question and why are required")
    if max(len(subject), len(question), len(why), len(str(args.get("nextProbe") or ""))) > 4000:
        raise ValueError("fields are limited to 4000 characters")
    links = [str(i) for i in (args.get("evidenceIds") or [])][:50]
    for link in links:
        ledger.get(link)
    with _lock:
        rows = ledger.unknowns()
        key = hashlib.sha256(f"{subject}\n{question}".encode("utf-8")).hexdigest()[:16]
        existing = next((r for r in rows if r.get("unknownId") == f"unk-{key}"), None)
        if existing:
            return {"ok": True, "unknown": existing, "replayed": True}
        row = {"unknownId": f"unk-{key}", "subject": subject, "question": question, "why": why, "nextProbe": str(args.get("nextProbe") or "").strip() or None, "evidenceIds": links,
               "status": "open", "recordedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "resolution": None, "updatedAt": None}
        rows.append(row)
        ledger.save_unknowns(rows[-5000:])
    return {"ok": True, "unknown": row, "replayed": False}


def tool_unknown_update(root: Path, ledger: Evidence, args: dict) -> dict:
    unknown_id, status = str(args.get("unknownId") or ""), str(args.get("status") or "")
    if status not in {"open", "resolved", "blocked"}:
        raise ValueError("status must be open, resolved or blocked")
    links = [str(i) for i in (args.get("evidenceIds") or [])][:50]
    for link in links:
        ledger.get(link)
    if status == "resolved" and not (links or args.get("resolution")):
        raise ValueError("A resolved unknown needs evidenceIds or a resolution text")
    with _lock:
        rows = ledger.unknowns()
        row = next((r for r in rows if r.get("unknownId") == unknown_id), None)
        if row is None:
            raise ValueError("No unknown with that id")
        row.update({"status": status, "resolution": str(args.get("resolution") or "").strip()[:4000] or row.get("resolution"), "evidenceIds": sorted(set(row.get("evidenceIds") or []) | set(links)),
                    "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        ledger.save_unknowns(rows)
    return {"ok": True, "unknown": row}


def tool_vuln_lookup(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_security import vuln_lookup
    if not any(args.get(k) for k in ("package", "cve", "keyword")):
        raise ValueError("Give package (+version, ecosystem), cve or keyword")
    body = vuln_lookup(root, package=args.get("package"), version=args.get("version"), ecosystem=args.get("ecosystem"), cve=args.get("cve"), keyword=args.get("keyword"),
                       offline=bool(args.get("offline")), limit=_int(args, "limit", 10, 1, 100))
    body["summary"] = body.get("summary") or f"vuln lookup {args.get('cve') or args.get('package') or args.get('keyword')}"
    subject = {"name": args.get("cve") or f"{args.get('package')}@{args.get('version') or '*'}" if args.get("package") or args.get("cve") else args.get("keyword"), "kind": "query"}
    return _finish(ledger, "rea.vuln_lookup", args, subject, body, provider="osv+nvd+kev+epss", authority="external-service", untrusted=True)


def tool_security_scan(root: Path, ledger: Evidence, args: dict) -> dict:
    from .rea_security import security_scan
    path = guard_path(args["path"])
    subject = subject_for(path, with_hash=path.is_file())
    body = security_scan(root, path, offline=bool(args.get("offline")), max_packages=_int(args, "maxPackages", 2000, 1, 20000), detail_limit=_int(args, "detailLimit", 60, 1, 500),
                         include_binaries=args.get("includeBinaries") is not False)
    body["summary"] = body.get("summary") or f"{len(body.get('findings') or [])} findings over {(body.get('inventory') or {}).get('count', '?')} packages"
    return _finish(ledger, "rea.security_scan", args, subject, body, provider="neyvia-rea+osv+kev+epss", authority="external-service" if not args.get("offline") else "controlled-replay", confidence="derived")


TOOLS = {"inspect": tool_inspect, "binary": tool_binary, "strings": tool_strings, "managed": tool_managed, "managed_calls": tool_managed_calls, "javascript": tool_javascript,
         "archive": tool_archive, "sqlite": tool_sqlite, "game": tool_game, "hashlink": tool_hashlink, "hashlink_build": tool_hashlink_build, "hashlink_build_status": tool_hashlink_build_status, "compare": tool_compare, "upstream": tool_upstream, "providers": tool_providers, "evidence": tool_evidence,
         "evidence_export": tool_evidence_export, "unknowns": tool_unknowns, "unknown_record": tool_unknown_record, "unknown_update": tool_unknown_update,
         "vuln_lookup": tool_vuln_lookup, "security_scan": tool_security_scan}
READ_TOOLS = frozenset("rea." + name for name in TOOLS if name not in {"evidence_export", "unknown_record", "unknown_update", "hashlink_build"})
WRITE_TOOLS = frozenset({"rea.evidence_export", "rea.unknown_record", "rea.unknown_update", "rea.hashlink_build"})


# Tools that open a file or folder nobody vouches for, with the seconds each may take. They read in a process of their own.
READ_APART = {"inspect": 120, "binary": 120, "strings": 120, "managed": 120, "managed_calls": 300, "javascript": 300, "archive": 120, "sqlite": 120,
              "game": 120, "hashlink": 300, "compare": 300}
HASHLINK_MEMORY = 4 * 1024 ** 3  # a large game's code, read whole


def run_reader(root: str, op: str, args: dict) -> dict:
    """One of READ_APART, inside the reader process: what the tool found, for the service to record."""
    return TOOLS[op](Path(root), _Unrecorded(Path(root)), args)


def handle(root, name: str, args: dict) -> dict:
    op = name.split(".", 1)[1] if name.startswith("rea.") else name
    if op not in TOOLS:
        raise ValueError(f"Unknown rea tool {name!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    root = Path(root).resolve()
    if op in READ_APART:
        # HashLink keeps the last game it read, so it has a reader for itself.
        limits = {"memory": HASHLINK_MEMORY, "lane": "hashlink"} if op == "hashlink" else {}
        found = read_apart("neyvia_rea", "run_reader", str(root), op, args, seconds=READ_APART[op], **limits)
        return _finish(Evidence(root), found["operation"], args, found["subject"], found["result"], **found["meta"])
    return TOOLS[op](root, Evidence(root), args)


def call(service, name: str, args: dict) -> dict:
    return handle(state_root(service), name, args)
