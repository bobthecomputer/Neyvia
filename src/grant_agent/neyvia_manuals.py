"""Grounded data manuals: compact views, typed execution and quarantined discoveries."""
from __future__ import annotations
import hashlib
import json
import logging
import re
import threading
import uuid
import os
import sys
from copy import deepcopy
from functools import lru_cache
from contextlib import contextmanager
from pathlib import Path
from jsonschema import Draft202012Validator
from .proof_ports import C7_PORT_SCHEMA
from .manual_versions import manual_call_context

REPO = Path(__file__).resolve().parents[2]
STALE_SEEN: set[str] = set()  # stale manuals already reported on stderr in this process
_COMPILED_MANIFEST = REPO / "config/fixcl_manual_cache.json"
_COMPILER_FILES = (
    "scripts/build_fixcl_manual_cache.py",
    "src/grant_agent/neyvia_manuals.py",
    "src/grant_agent/cl/manuals.py",
    "src/grant_agent/cl/parser.py",
    "src/grant_agent/cl/schema.py",
    "src/neyvia_cl/parser.py",
    "src/neyvia_cl/schema.py",
    "src/neyvia_cl/goal_compiler.py",
    "src/grant_agent/cl/integration.py",
    "src/grant_agent/cl/contract_sources.py",
    "src/grant_agent/cl/tokens.py",
    "src/grant_agent/manual_contracts.py",
)


def local_attestation():
    return REPO / ".agent_control/cl/verified-manual-seal"


def seal_digest(manifest):
    from importlib.metadata import version
    dependencies = [sys.implementation.cache_tag, version("jsonschema"), version("referencing"),
                    version("jsonschema-specifications")]
    payload = json.dumps([dependencies, manifest], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def verified_local_seal():
    manifest = _compiled_manifest()
    try:
        if manifest and local_attestation().read_text(encoding="ascii") == seal_digest(manifest):
            return manifest
    except (OSError, UnicodeError):
        pass
    return {}


@lru_cache(maxsize=1)
def _install_guard_images(stamp, local_stamp):
    from neyvia_cl.goal_compiler import install_images
    install_images(verified_local_seal().get("guardPrograms", {}))


def install_guard_images():
    try:
        local_stamp = local_attestation().stat().st_mtime_ns
    except FileNotFoundError:
        local_stamp = None
    # Changed manual bytes produce new expression keys and never invalidate a
    # program for an identical expression. Only the seal and compiler matter here.
    paths = [_COMPILED_MANIFEST, *(REPO / name for name in _COMPILER_FILES)]
    try:
        stamp = tuple((st.st_mtime_ns, st.st_size) for st in (p.stat() for p in paths))
    except FileNotFoundError:
        stamp = None
    _install_guard_images((stamp, os.environ.get("NEYVIA_MANUAL_CACHE_BYPASS")), local_stamp)


def catalog_stamp(*, include_manifest=False):
    """Observe the same catalog files without repeated glob/stat path walks."""
    rows = []
    for directory, suffix in ((REPO / 'manuals', '.manual.json'),
                              (REPO / 'manuals/cl', '.cl')):
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.endswith(suffix):
                    state = entry.stat()
                    rows.append((entry.path, state.st_mtime_ns, state.st_size))
    paths = [REPO / 'config/neyvia_manuals.json',
             *(REPO / name for name in _COMPILER_FILES)]
    if include_manifest:
        paths.append(REPO / 'config/fixcl_manual_cache.json')
    for path in paths:
        try:
            state = path.stat()
            rows.append((str(path), state.st_mtime_ns, state.st_size))
        except FileNotFoundError:
            rows.append((str(path), None, None))
    return tuple(sorted(rows))


def _compiled_manifest():
    bypass = os.environ.get('NEYVIA_MANUAL_CACHE_BYPASS')
    if bypass == "1":
        return {}
    return _compiled_manifest_at(catalog_stamp(include_manifest=True), bypass)


@lru_cache(maxsize=2)
def _compiled_manifest_at(stamp, bypass):
    """Admit only artifacts compiled from these exact sources and compiler."""
    if bypass == "1" or not _COMPILED_MANIFEST.is_file():
        return {}
    try:
        manifest = json.loads(_COMPILED_MANIFEST.read_text(encoding="utf-8"))
        if manifest.get("schema") != "neyvia.compiled-manual-cache.v1":
            return {}
        if manifest.get("compiler") != {name: hashlib.sha256((REPO / name).read_bytes()).hexdigest()
                                        for name in _COMPILER_FILES}:
            return {}
        return manifest
    except (OSError, ValueError, TypeError):
        return {}


def compiled_index_lines():
    """Return build-checked token-bounded index lines for this exact catalog."""
    manifest = _compiled_manifest()
    if (manifest.get("indexSourceSha256") == hashlib.sha256(
            (REPO / "config/neyvia_manuals.json").read_bytes()).hexdigest()
            and isinstance(manifest.get("indexLines"), list)):
        return list(manifest["indexLines"])
    return None


def compiled_manual_owners():
    """Exact catalog owner hints; a missing/stale hint requires full loading."""
    stamp = catalog_stamp(include_manifest=True)
    result = _compiled_manual_owners_at(stamp, os.environ.get('NEYVIA_MANUAL_CACHE_BYPASS'))
    # A catalog edited during admission may not reuse the preceding verdict.
    return result if stamp == catalog_stamp(include_manifest=True) else None


@lru_cache(maxsize=2)
def _compiled_manual_owners_at(stamp, bypass):
    manifest = _compiled_manifest_at(stamp, bypass)
    if (manifest.get("indexSourceSha256") == hashlib.sha256(
            (REPO / "config/neyvia_manuals.json").read_bytes()).hexdigest()
            and isinstance(manifest.get("toolOwners"), dict)
            and isinstance(manifest.get("procedureOwners"), dict)):
        try:
            if all(hashlib.sha256((REPO / row["source"]).read_bytes()).hexdigest() == row["sourceSha256"]
                   and hashlib.sha256((REPO / row["artifact"]).read_bytes()).hexdigest() == row["artifactSha256"]
                   for row in manifest.get("manuals", {}).values()):
                return manifest["toolOwners"], manifest["procedureOwners"]
        except (OSError, KeyError, TypeError):
            pass
    return None


# Sized for the whole catalog (156 manuals, 6.5 MB of JSON on 21 Oct): at 64, one pass over every manual (the
# manual index, a chat start) evicted each entry before its next use, so every pass re-parsed every artifact.
@lru_cache(maxsize=512)
def _cached_artifact(raw):
    return json.loads(raw)


TEXT = {"type": "string"}
SCOPE = {"type": "array", "items": TEXT, "description": "Optional restriction on nested tools; never grants authority"}
DEFINITIONS = [
    ("verify.edges", "Generate adversarial native inputs and execute reviewed generative feature-family fixtures in a fresh worker. Unmapped semantic pairs retain exact requirements; admission never earns semantic coverage or release readiness.",
     {"port": C7_PORT_SCHEMA, "schemaOnly": {"type": "boolean"}, "semanticFixtures": {"type": "boolean"}, "families": {"type": "array", "items": TEXT, "minItems": 1, "uniqueItems": True}}, ["port"]),
    ("verify.edges.status", "Read the last adversarial campaign summary and its source freshness; optionally require every case in one selected family to pass. Never reruns effects.", {"family": TEXT}, []),
    ("verify.status", "Read the latest executable-contract/startup receipt without replaying actions.", {}, []),
    ("verify.area", "Read one proof area's own last verification (and one adapter chapter's) without replaying anything: area is {area, ok, contracts, cases, at, sourceStable}, or null with available false when that area never ran here.",
     {"area": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]*$"}, "chapter": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]*$"}}, ["area"]),
    ('verify', 'Run executable manual contracts and startup self-checks in isolated scratch state; report uncovered tests and blocked external procedures.', {'areas': {'type': 'array', 'items': {'type': 'string', 'enum': ['intelligent-memory', 'a-capabilities', 'a-cli', 'a-control', 'a-livecontrol', 'a-native-sessions', 'a-providers', 'a-sessions', 'awareness', 'd-host', 'd-native', 'd-nearby', 'd-neyvia', 'd-onboarding', 'd-runtime', 'd-ui-planning', 'dictation', 'frontend', 'frontend-models', 'notes-files', 'proofs-b-adapters', 'proofs-b-browser', 'proofs-b-desktop', 'proofs-b-engine', 'proofs-b-harness', 'proofs-c-control', 'proofs-c-frontend', 'proofs-c-intent', 'proofs-c-missions', 'proofs-c-mobile', 'proofs-c-models', 'proofs-c-runtime', 'proofs-e-chat', 'proofs-e-frontend', 'proofs-e-host', 'proofs-e-models', 'proofs-e-release', 'proofs-e-shell', 'proofs-e-sv', 'proofs-e-wz', 'settings']}, 'minItems': 1, 'uniqueItems': True}, 'includeManuals': {'type': 'boolean', 'default': True, 'description': 'False runs selected areas only and can never establish startup completeness.'}, 'adapterChapters': {'type':'array', 'items':{'type':'string','enum':['git','handoff','html','ocr','publication','sync','release']}, 'minItems':1,'uniqueItems':True,'description':'Selected B adapter chapters only; areas must be proofs-b-adapters and completeness remains false.'}}, []),
    ("manual.index", "List grounded manuals and chapters.", {}, []),
    ("manual.load", "Read one manual chapter. Always answers: an unknown chapter opens the nearest one and says so.",
     {"id": TEXT, "chapter": TEXT, "offset": {"type": "integer", "minimum": 0},
      "maxChars": {"type": "integer", "description": "512 to 20000 characters a page; 8000 when left out"},
      "proofs": {"type": "boolean", "description": "true adds the manual's proof contracts, for work on Neyvia itself"}}, ["id"]),
    ("manual.validate", "Validate tools, live schemas, observers, checks and typed steps.", {"id": TEXT}, []),
    ("manual.observe", "Read a named observer and verify its result shape.", {"id": TEXT, "state": TEXT, "inputs": {"type": "object"}, "chapter": TEXT, "scopeTools": SCOPE}, ["id", "state"]),
    ("manual.run", "Execute typed steps and checks; stop at JUDGE. Resume runId with explicit decisions. Nested calls retain authority.", {"id": TEXT, "procedure": TEXT, "inputs": {"type": "object"}, "chapter": TEXT, "runId": TEXT, "decisions": {"type": "object", "additionalProperties": TEXT}, "evidence": TEXT, "scopeTools": SCOPE}, ["id", "procedure"]),
    ("manual.frontier", "Save a quarantined patch; never change live manuals.", {"id": TEXT, "note": {"type": "string", "minLength": 1, "maxLength": 4000}, "observed": {"type": "object"}}, ["id", "note", "observed"]),
    ("manual.patches", "List quarantined patches; promotion requires explicit source review.", {"id": TEXT}, []),
    ("manual.project", "Project a durable state handle by JSON Pointer, offset and limit.", {"handle": TEXT, "path": TEXT, "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, ["handle"]),
    ("manual.versions", "Read workspace manual version lineage and demoted procedures.", {"id": TEXT}, ["id"]),
    ("manual.rollback", "Restore an intact known manual revision by CAS; existing sessions retain pins.", {"id": TEXT, "sha256": TEXT, "expectedSha256": TEXT, "reviewer": TEXT, "reason": TEXT}, ["id", "sha256", "expectedSha256", "reviewer", "reason"]),
    ("manual.patch.apply", "Explicitly approve a grounded quarantined patch in this workspace; CAS hash required.", {"id": TEXT, "patchId": TEXT, "expectedSha256": TEXT, "approved": {"const": True}, "reviewer": TEXT, "evidence": {"type": "array", "items": TEXT, "minItems": 1}}, ["id", "patchId", "expectedSha256", "approved", "reviewer", "evidence"]),
    ("manual.demote", "Quarantine removal of an obsolete procedure; explicit patch.apply promotes it.", {"id": TEXT, "chapter": TEXT, "procedure": TEXT, "reason": TEXT}, ["id", "chapter", "procedure", "reason"]),
    ("manual.recovery.bind", "Bind a typed recovery procedure to an observed failed run; never replay failed effects.", {"runId": TEXT, "chapter": TEXT, "procedure": TEXT, "inputs": {"type": "object"}}, ["runId", "chapter", "procedure", "inputs"]),
    ("manual.recover", "Run a recovery bound to this exact failure through original permissions/checks.", {"runId": TEXT, "recipeId": TEXT, "scopeTools": SCOPE}, ["runId", "recipeId"]),
    ("manual.compile", "Compile N verified identical runs to a hash-bound, input-bound executable script.", {"id": TEXT, "chapter": TEXT, "procedure": TEXT, "inputs": {"type": "object"}, "minRuns": {"type": "integer", "minimum": 2, "maximum": 100}}, ["id", "procedure"]),
    ("manual.compiled", "List durable compiled scripts and stale manual versions.", {"id": TEXT}, []),
    ("manual.script.run", "Execute a compiled script without model calls; varied or changed judgements stop at JUDGE.", {"scriptId": TEXT, "inputs": {"type": "object"}, "runId": TEXT, "decisions": {"type": "object", "additionalProperties": TEXT}, "evidence": TEXT, "scopeTools": SCOPE}, ["scriptId"]),
    ("state", "Observe projects, panes, settings, apps and active provider runs.", {}, []),
]
_LOCK = threading.RLock()

for _name, _, _props, _required in DEFINITIONS:
    if _name == "manual.observe":
        _props.update(stream=TEXT, previousHandle=TEXT, reset={"type": "boolean"})
    if _name == "manual.frontier":
        _props["operations"] = {"type": "array", "items": {"type": "object"}, "maxItems": 100}

@contextmanager
def execution_lock(root):
    """Serialize all effects and log writes across MCP/backend processes."""
    with (root / "manual-execution.lock").open("a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        try:
            lock()
        except OSError as exc:
            raise RuntimeError("Another manual run is executing in this workspace; retry after it returns") from exc
        try:
            yield
        finally:
            handle.seek(0)
            unlock()

def records():
    # The folder times change when a manual file is added or removed; checking 386 files on every call took 0.1 s.
    paths = (REPO / "config/neyvia_manuals.json", REPO / "manuals", REPO / "manuals/cl")
    return [dict(row) for row in _records(tuple(path.stat().st_mtime_ns for path in paths))]


@lru_cache(maxsize=2)
def _records(stamp):
    # A registered manual whose files are absent from this checkout (registered ahead of its uncommitted files) is
    # left out instead of failing every manual-backed tool call; cl_compile_manuals --check still reports the gap.
    rows = json.loads((REPO / "config/neyvia_manuals.json").read_text(encoding="utf-8"))["manuals"]
    return [row for row in rows if (REPO / row["path"]).is_file() and (not row.get("clSource") or (REPO / row["clSource"]).is_file())]

@lru_cache(maxsize=512)
def _compiled_manual_source(source):
    """Cache by exact source content; callers receive a private mutable copy."""
    from .cl.manuals import cl_to_manual
    return cl_to_manual(source)


_SOUND: set = set()  # digests of manual sources whose structure this process already checked

def document(record, *, allow_stale=False, private=True, manifest=None):
    """(raw source, manual) for one index record. A CL manual whose compiled artifact no longer matches its source
    raises, unless ``allow_stale``: runtime contract checks then use the source's own projection (validated below), so
    one manual edited before recompiling never blocks every tool that manual shares; the generators' --check still
    refuses the stale artifact. ``private=False`` returns the shared cached manual for a caller that only reads it;
    ``manifest`` lets a pass over every manual admit them against one cache manifest read."""
    path = (REPO / record.get("clSource", record["path"])).resolve()
    path.relative_to((REPO / "manuals").resolve())
    if path.stat().st_size > 1000000:
        raise ValueError("Manual exceeds 1MB; split it")
    raw = path.read_bytes()
    trusted = False
    if record.get("clSource"):
        artifact_path = (REPO / record["path"]).resolve()
        artifact_path.relative_to((REPO / "manuals").resolve())
        artifact_raw = artifact_path.read_bytes()
        admission = (_compiled_manifest() if manifest is None else manifest).get("manuals", {}).get(record["id"], {})
        trusted = (admission.get("source") == record["clSource"] and admission.get("artifact") == record["path"]
                   and admission.get("sourceSha256") == hashlib.sha256(raw).hexdigest()
                   and admission.get("artifactSha256") == hashlib.sha256(artifact_raw).hexdigest())
        if trusted:
            # The checked-in manifest is emitted only after full CL projection,
            # artifact equality, and schema validation. Private copies prevent
            # callers from mutating another call's manual.
            data = _cached_artifact(artifact_raw)
            data = deepcopy(data) if private else data
        else:
            data = _compiled_manual_source(raw.decode("utf-8"))
            data = deepcopy(data) if private else data
            artifact = json.loads(artifact_raw)
            if artifact != data:
                if not allow_stale:
                    raise ValueError("Compiled manual artifact is stale; run scripts/cl_compile_manuals.py")
                if record["id"] not in STALE_SEEN:
                    STALE_SEEN.add(record["id"])
                    print(f"neyvia manuals: {record['id']} artifact is stale; using its validated source projection "
                          "(run scripts/cl_compile_manuals.py)", file=sys.stderr, flush=True)
    else:
        data = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if not trusted and digest not in _SOUND:
        from .manual_contracts import validate_structure
        validate_structure(data)
        _SOUND.add(digest)
    if data["id"] != record["id"]:
        raise ValueError("Manual ID differs from its index")
    return raw, data

def stale_manuals():
    """IDs of CL manuals whose compiled artifact no longer matches its source. Releases refuse to ship any."""
    stale = []
    for record in records():
        try:
            document(record)
        except ValueError as exc:
            if "artifact is stale" in str(exc):
                stale.append(record["id"])
            else:
                raise
    return stale

def get_manual(identity, root=None, *, lesson_root=None):
    record = next((row for row in records() if row["id"] == identity), None)
    if not record:
        raise ValueError("Unknown manual ID; use manual.index")
    from .manual_versions import session_manual
    if root is not None:
        selected = session_manual(root, identity)
        if selected is not None:
            return record, *selected
    # Runtime loading never lets one manual edited before recompiling stop every chat:
    # the source projection is validated in document(); releases still refuse stale artifacts.
    raw, data = document(record, allow_stale=True)
    digest = hashlib.sha256(raw).hexdigest()
    if root is not None:
        from .manual_versions import revision
        digest, data = revision(root, identity, digest, data)
        # Measured lesson versions overlay this selected workspace only. Base
        # manuals and explicitly promoted JSON revisions remain recoverable.
        import sqlite3
        from .lesson_evolver import service_for
        try:
            lessons = service_for(lesson_root if lesson_root is not None else Path(root).parent).active_lines(manual=identity)
        except sqlite3.Error:
            # Lessons add to a manual. A store that cannot be read must not stop the tool the manual describes.
            logging.getLogger("neyvia.manuals").warning("the lessons of %s could not be read; manual %s is used without them", root, identity, exc_info=True)
            lessons = []
        if lessons:
            data = deepcopy(data)
            chapter = next(iter(data["chapters"].values()))
            from .cl_skill import JUDGE_HEAD, _split_gloss
            for lesson in lessons:
                line = lesson["line"]
                if lesson["kind"] == "guidance":
                    quoted = re.search(r'"(?:[^"\\]|\\.)*"', line)
                    if quoted:
                        chapter["guidance"].append(json.loads(quoted.group()))
                elif lesson["kind"] == "judge":
                    head, gloss = _split_gloss(line[2:])
                    match = JUDGE_HEAD.match(head)
                    chapter["judge"]["lesson_" + lesson["id"]] = {"question": json.loads(match["question"]), "options": match["options"].split("|"), "constraints": gloss}
                elif lesson["kind"] == "pitfall":
                    failure, _, recovery = line[2:].partition(" -> ")
                    chapter["pitfalls"].append({"failure": failure, "recovery": recovery})
            digest = hashlib.sha256(json.dumps([digest, lessons], sort_keys=True).encode()).hexdigest()
    if root is not None:
        selected = session_manual(root, identity, digest, data, sources={
            "sourceSha256": hashlib.sha256(raw).hexdigest(),
            "artifactSha256": hashlib.sha256((REPO / record["path"]).read_bytes()).hexdigest()})
        if selected is not None:
            digest, data = selected
    return record, digest, data

_INDEX_MEMO: dict = {}


def _revision_stamp(root):
    """The workspace's promoted manual revisions; each pointer names a content-addressed file."""
    if root is None:
        return None
    try:
        with os.scandir(Path(root) / "manual-versions") as entries:
            return tuple(sorted((entry.name, entry.stat().st_mtime_ns, entry.stat().st_size)
                                for entry in entries if entry.name.endswith(".json")))
    except FileNotFoundError:
        return ()


def index(root=None):
    """Every manual's chapter names, as get_manual() would load them for ``root``. Lesson overlays only add lines
    inside the first chapter, so the index reads the shared cached manuals plus any promoted revision, and keeps the
    answer until a manual, the compiler, the cache manifest or a revision pointer changes (21 Oct: the tool path
    spent 10-12 s per call copying every manual and opening the lesson store twice per manual)."""
    key = (catalog_stamp(include_manifest=True), os.environ.get("NEYVIA_MANUAL_CACHE_BYPASS"),
           None if root is None else str(root), _revision_stamp(root))
    rows = _INDEX_MEMO.get(key)
    if rows is None:
        manifest = _compiled_manifest()
        rows = []
        for record in records():
            raw, data = document(record, allow_stale=True, private=False, manifest=manifest)
            if root is not None and key[3]:
                from .manual_versions import revision
                data = revision(Path(root), record["id"], None, data)[1]
            rows.append((record["id"], record["description"], tuple(data["chapters"])))
        if len(_INDEX_MEMO) >= 8:
            _INDEX_MEMO.clear()
        _INDEX_MEMO[key] = rows
    from .manual_versions import pinned_index
    rows = pinned_index(root, rows)
    return {"schema": "neyvia.manual-index.v2",
            "manuals": [{"id": identity, "description": description, "chapters": list(chapters)}
                        for identity, description, chapters in rows],
            "load": "neyvia.manual.load(id, chapter)"}

def prompt_index():
    return ("NEYVIA MANUAL · " + " · ".join(row["id"] for row in records()) + "\nRead manual.load(id='neyvia',chapter='overview'), then relevant chapters. "
            "STATE/ACTIONS/CHECKS are grounded; run stops at JUDGE. Search/describe/call retains tools and approvals. Frontier patches stay quarantined.")

def discovery_description(command_summary):
    return "Search and describe exact tools; schemas are deferred. " + command_summary + " " + prompt_index()

def render_legacy(chapter, schemas, proofs=None):
    lines = ["INDEX " + chapter["title"]]
    compact = lambda item: json.dumps(item, separators=(',', ':'))
    for name, row in chapter["state"].items():
        lines.append(f"STATE {name}: {row['tool']}({compact(row['args'])}) → {compact(row['shape'])}")
    for name, row in chapter["actions"].items():
        schema = schemas[row["schema"]]
        signature = ",".join(key + ("" if key in schema.get("required", []) else "?") for key in schema.get("properties", {}))
        lines.append(f"ACTIONS {name}={row['tool']}({signature}); pre={row['pre']}; effect={row['effect']}; {'reversible' if row['reversible'] else '⚠ review authority'}")
    for name, row in chapter["checks"].items():
        lines.append(f"CHECKS {name}: {row['tool']}({compact(row['args'])}) {compact(row['expect'])}")
    for name, row in chapter["procedures"].items():
        chain = " → ".join("JUDGE:" + step["judge"] if "judge" in step else step["action"] + (" [" + step["check"] + "]" if step.get("check") else "") for step in row["steps"])
        lines.append(f"PROCEDURE {name}({','.join(row['inputs'].get('properties', {}))}): {row['goal']} → {chain}")
        lines.append(f"STEPS {name}: {compact(row['steps'])}")
    for name, row in chapter["judge"].items():
        lines.append(f"JUDGE {name}: {row['question']} options={','.join(row['options'])}; {row['constraints']}")
    lines += [f"PITFALL {row['failure']} → {row['recovery']}" for row in chapter["pitfalls"]]
    lines += ["FRONTIER " + row for row in chapter["frontier"]]
    lines += ["GUIDANCE " + row for row in chapter["guidance"]]
    for contract in (proofs or {}).get("contracts", []):
        lines.append("CONTRACT " + contract["id"] + " " + contract["phase"] + ": " + contract["claim"])
        lines.append("CHECKED " + "; ".join(contract["checkedAt"]) + " I " + "; ".join(contract["impact"]))
    return "\n".join(lines) + "\n"

def render(chapter, schemas, proofs=None, *, layer="manual", source_version="1.0"):
    from .cl.manuals import render_chapter
    text = render_chapter(chapter, schemas, layer=layer, source_version=source_version)
    # Proofs are trusted host declarations, never model-authored code or
    # CL 1.1 awareness tags. Preserve their exact executable metadata.
    return text + "".join("-- @proof " + json.dumps(contract, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
                          for contract in (proofs or {}).get("contracts", []))

def unwrap(value):
    while isinstance(value, dict) and (isinstance(value.get('toolResult'), dict) or
                                     "tool" in value and isinstance(value.get("result"), dict)):
        if value.get("ok") is False:
            failure = value.get("failure") if isinstance(value.get("failure"), dict) else {}
            raise RuntimeError(value.get("error") or failure.get("message") or value.get("status") or "Tool failed")
        value = value['toolResult'] if isinstance(value.get('toolResult'), dict) else value["result"]
    if isinstance(value, dict) and value.get("ok") is False:
        raise RuntimeError(value.get("error") or value.get("message") or value.get("status") or "Tool failed")
    return value


def checked_action_output(registry, name, output, *, refused=False):
    """Resolve only this registry's exact saved native result after dispatch.

    ``refused``: also when the action did not happen, so the person's button can say why, or ask (approvalId)."""
    if refused and isinstance(output, dict) and "result" not in output and output.get("ok") is False:
        try:
            saved = _saved_action(registry, name, output) or {}
        except (OSError, ValueError):
            saved = {}  # e.g. saved as done, then found uncertain: the refusal keeps its own reason
        error = (output.get("error") or saved.get("error") or (saved.get("result") or {}).get("error")
                 or (output.get("failure") or {}).get("message"))
        from .action_receipts import _safe_tool_result
        return {**output, **({"error": error} if error else {}),
                **({"tool": name, "result": _safe_tool_result(saved["result"])} if "result" in saved else {})}
    if not isinstance(output, dict) or "result" in output or output.get("ok") is not True:
        return output
    saved = _saved_action(registry, name, output)
    if saved is None:
        return output
    from .action_receipts import _safe_tool_result
    return {**output, "tool": name, "result": _safe_tool_result(saved["result"])}


def _saved_action(registry, name, output):
    """The receipt this very answer names, from this registry's own store; None when it names none."""
    raw = output.get("receipt_path")
    if not raw:
        return None
    original = Path(raw)
    path = original.resolve()
    base = registry.receipt_root.resolve()
    from .tool_receipts import owns
    if (original.is_symlink() or not owns(base, path) or path.is_symlink()
            or path.stat().st_size > 4 * 1024 * 1024):
        raise ValueError("Native result receipt is outside its owning store or bound")
    saved = json.loads(path.read_text(encoding="utf-8"))
    if (saved.get("tool") != name or saved.get("receipt_id") != output.get("receipt_id")
            or saved.get("ok") is not output["ok"]):
        raise ValueError("Native result receipt does not match this action")
    return saved

def select(value, path):
    for key in (path if isinstance(path, list) else path.split(".")) if path else []:
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value

def resolve(value, inputs, results, root=None):
    if isinstance(value, dict) and set(value) == {"$input"}:
        return inputs[value["$input"]]
    if isinstance(value, dict) and set(value) == {"$path"}:
        path = Path(inputs[value["$path"]]).expanduser()
        return str((path if path.is_absolute() else root / path).resolve())
    if isinstance(value, dict) and set(value) == {"$result"}:
        name, _, path = value["$result"].partition(".")
        return select(results[name], path)
    if isinstance(value, dict):
        return {key: resolve(item, inputs, results, root) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, inputs, results, root) for item in value]
    return value

def expect(value, rule, inputs, results, root):
    try:
        selected = select(value, resolve(rule["path"], inputs, results, root))
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    if rule["op"] == "exists":
        return True
    if rule["op"] == "schema":
        return Draft202012Validator(resolve(rule["schema"], inputs, results, root)).is_valid(selected)
    wanted = resolve(rule.get("value"), inputs, results, root)
    return selected == wanted if rule["op"] == "eq" else wanted in selected

_GROUNDED: dict = {}


def drifted(data, registry, digest):
    """Every entry of this manual its live tools no longer match ([] when none), worked out once per manual version
    and tool catalog. An unsound manual still raises."""
    from .manual_contracts import ToolDrift, live_tool, validate_grounding
    tools = sorted({row["tool"] for chapter in data["chapters"].values() for section in ("state", "actions", "checks")
                    for row in chapter[section].values()})
    live = json.dumps([(tool, live_tool(registry, tool)) for tool in tools if tool in registry._specs], sort_keys=True)
    key = (data["id"], digest, hashlib.sha256(live.encode()).hexdigest())
    if key not in _GROUNDED:
        controls = get_manual('manuals-next')[2] if data['id'] == 'manuals-next' else None
        try:
            validate_grounding(data, registry, canonical_controls=controls)
            rows = []
        except ToolDrift as exc:
            rows = exc.rows
        if len(_GROUNDED) >= 512:
            _GROUNDED.pop(next(iter(_GROUNDED)))
        _GROUNDED[key] = rows
    return deepcopy(_GROUNDED[key])


def admit(data, registry, digest, chapter, section, name):
    """Refuse one procedure or state whose own tools changed; drift elsewhere in the manual does not stop it."""
    problem = next((row["problem"] for row in drifted(data, registry, digest)
                    if (row["chapter"], row["section"], row["name"]) == (chapter, section, name)), None)
    if problem:
        raise ValueError(data["id"] + "." + name + " did not run: " + problem)


def validate(data, registry):
    from .manual_contracts import validate_grounding
    canonical_controls = get_manual('manuals-next')[2] if data['id'] == 'manuals-next' else None
    validate_grounding(data, registry, canonical_controls=canonical_controls)
    procedures = [{"chapter": name, "procedure": key, "tools": sorted({chapter["actions"][step["action"]]["tool"] for step in row["steps"] if "action" in step} |
        {chapter["checks"][step["check"]]["tool"] for step in row["steps"] if step.get("check")})}
        for name, chapter in data["chapters"].items() for key, row in chapter["procedures"].items()]
    observers = [{"chapter": name, "state": key, "tools": [row["tool"]]} for name, chapter in data["chapters"].items() for key, row in chapter["state"].items()]
    return {"id": data["id"], "chapters": len(data["chapters"]), "grounded": True, "procedures": procedures, "observers": observers}

_REGISTRIES: dict = {}


def live_registry(root):
    """One registry per workspace for manual calls that bring none; building it takes seconds on a busy PC. A
    marketplace change makes a new one."""
    from .native_tools import NativeToolRegistry
    market = Path(root) / ".agent_control/source-marketplace"
    stamp = tuple(path.stat().st_mtime_ns if path.is_file() else None for path in (market / "catalog.json", market / "bundled-mods.json"))
    held = _REGISTRIES.get(str(root))
    if held is None or held[0] != stamp:
        if len(_REGISTRIES) >= 4:
            _REGISTRIES.pop(next(iter(_REGISTRIES)))
        held = _REGISTRIES[str(root)] = (stamp, NativeToolRegistry(root))
    return held[1]


# What a job does in the folder it works in. All else (Neyvia's own tools, saved work, the web, every receipt) stays with
# the service, whichever project the job is for.
IN_FOLDER = ("workspace.", "runtime.", "terminal.", "python.", "context.", "page.", "image.", "video.", "preview.", "host.", "environment.",
             "experiment.")
_PLACED: dict = {}


def folder_registry(root, folder):
    """The registry of a job that works in a chat's folder (caller_paths.work_folder): its file, command and Python tools
    act there. ``.service`` is the service's own registry."""
    from .native_tools import NativeToolRegistry
    service, folder = live_registry(root), Path(folder).resolve()
    if folder == service.root:
        return service
    held = _PLACED.get(str(folder))
    if held is None or held.service is not service:
        held = share_service_tools(NativeToolRegistry(folder), service)
        if len(_PLACED) >= 4:
            _PLACED.pop(next(iter(_PLACED)), None)
        _PLACED[str(folder)] = held
    return held


def share_service_tools(registry, service):
    """``registry`` with every tool that does not work in its folder taken from the service's registry."""
    for name, spec in service._specs.items():
        if name.startswith(IN_FOLDER):
            continue
        registry._specs[name] = spec
        if name in service._handlers:
            registry._handlers[name] = service._handlers[name]
        else:
            registry._handlers.pop(name, None)
    registry.service, registry.receipt_root = service, service.receipt_root
    return registry


def context(service, dispatcher=None, registry=None):
    if registry is None:
        registry = live_registry(service.bus.root)
    if dispatcher is None:
        dispatcher = lambda tool, arguments, action_id="": registry.call(tool, arguments)
    return registry, dispatcher

def chapter_entry(data, chapter, section, name):
    found = [(key, item, item[section][name]) for key, item in data["chapters"].items() if (not chapter or key == chapter) and name in item[section]]
    if len(found) != 1:
        raise ValueError("Unknown or ambiguous " + section + " entry; specify chapter")
    return found[0]

def run(service, args, registry, dispatch, *, compiled=None):
    _, digest, data = get_manual(args["id"], service.bus.root / ".neyvia")
    live = data["id"] == "remote"
    if live and (compiled or args.get("runId")):
        raise ValueError("Remote observations are volatile; run a fresh procedure")
    try:
        chapter, chapter_data, procedure = chapter_entry(data, args.get("chapter"), "procedures", args["procedure"])
    except ValueError as exc:
        return detected_frontier(service, data["id"], digest, "unmapped-procedure", {"chapter": args.get("chapter"), "procedure": args["procedure"], "error": str(exc)})
    admit(data, registry, digest, chapter, "procedures", args["procedure"])
    # Canonical controls are CL entrypoints, not permission to recurse through
    # the native manual runner. Keep nested execution barred before any write.
    safe_controls = {'index', 'patches', 'project', 'versions', 'compiled', 'frontier', 'demote', 'patch.apply', 'rollback'}
    if any('action' in step and chapter_data['actions'][step['action']]['tool'].startswith('neyvia.manual.')
           and chapter_data['actions'][step['action']]['tool'].removeprefix('neyvia.manual.') not in safe_controls
           for step in procedure['steps']):
        raise ValueError('Recursive manual execution is forbidden')
    def with_defaults(inputs):
        return {**{key: deepcopy(field['default']) for key, field in procedure['inputs'].get('properties', {}).items()
                   if 'default' in field}, **(inputs or {})}
    root = service.bus.root / ".neyvia"
    root.mkdir(parents=True, exist_ok=True)
    place = getattr(registry, "root", None) or service.bus.root  # a relative path means the folder its tools work in
    decisions = args.get("decisions") or {}
    with _LOCK, execution_lock(root):
        if get_manual(args["id"], root)[1] != digest or (compiled and compiled["sha256"] != digest):
            raise ValueError("Manual changed before execution; reload or recompile")
        identity = args.get("runId") or uuid.uuid4().hex
        if not re.fullmatch(r"[a-f0-9]{32}", identity):
            raise ValueError("runId must be a returned run identity")
        state_path = root / "manual-runs" / (identity + ".json")
        if args.get("runId"):
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            for key, value in {"id": data["id"], "chapter": chapter, "procedure": args["procedure"], "sha256": digest}.items():
                if saved[key] != value:
                    raise ValueError("Resume must use original manual, procedure and hash")
            if "inputs" in args and with_defaults(args["inputs"]) != saved["inputs"]:
                raise ValueError("Resume cannot replace original inputs")
            if "scopeTools" in args and args["scopeTools"] != saved.get("scopeTools"):
                raise ValueError("Resume cannot replace the original nested-tool restriction")
            if saved.get("compiledArtifactId") != (compiled or {}).get("scriptId"):
                raise ValueError("Resume must use the original compiled artifact or ordinary runner")
            if saved["status"] == "completed":
                return {"ok": True, **saved, "replayed": True}
            if saved["status"] != "judge":
                return {"ok": False, "status": "blocked", "runId": identity, "error": "Interrupted or failed run needs reconciliation; effects will not be replayed"}
        else:
            if decisions:
                raise ValueError("Decisions require a returned judge runId")
            saved = {"runId": identity, "id": data["id"], "chapter": chapter, "procedure": args["procedure"], "sha256": digest, "inputs": with_defaults(args.get("inputs")), "nextStep": 0, "results": {}, "decisions": {}, "checks": [], "status": "running"}
            if compiled:
                saved.update(compiledArtifactId=compiled["scriptId"], decisions=dict(compiled["fixedDecisions"]))
            if "scopeTools" in args:
                saved["scopeTools"] = args["scopeTools"]
        if "scopeTools" in saved:
            Draft202012Validator(SCOPE).validate(saved["scopeTools"])
            nested = next(row["tools"] for row in validate(data, registry)["procedures"] if row["chapter"] == chapter and row["procedure"] == args["procedure"])
            if any(tool not in saved["scopeTools"] for tool in nested):
                raise PermissionError("Procedure contains a tool outside the caller's nested-tool restriction")
        Draft202012Validator(procedure["inputs"]).validate(saved["inputs"])
        def persist():
            if live: return
            from .durability import atomic_write_json
            atomic_write_json(state_path, saved)
        def event(kind, **details):
            if live: return
            from .ui_command_bus import now
            from .durability import append_jsonl_durable
            append_jsonl_durable(root / "manual-runs.jsonl", {"at": now(), "runId": identity, "id": data["id"], "chapter": chapter, "sha256": digest, "procedure": args["procedure"], "compiledArtifactId": saved.get("compiledArtifactId"), "event": kind, **details})
        pending = saved.get("judge")
        if decisions:
            if not pending or set(decisions) != {pending["id"]} or decisions[pending["id"]] not in pending["options"]:
                raise ValueError("Choose exactly one offered option for the pending judge")
            if pending.get("kind", "human") == "model":
                from .judgment_evidence import verify
                ok, why = verify(args.get("evidence"), pending.get("evidence"), [service.bus.root, root], [])
                if not ok:  # a recorded option alone never stands in for the screenshot/artifact it judges
                    raise ValueError("Model judgment is not bound to current evidence: " + why + " (pass evidence as path#sha256)")
                saved.setdefault("judgmentEvidence", {})[pending["id"]] = args["evidence"]
            saved["decisions"].update(decisions)
            saved.setdefault("explicitDecisions", []).extend(decisions)
            event("decision", decisions=decisions)
            saved.pop("judge", None)
        saved["status"] = "running"
        persist()
        event("resume" if args.get("runId") else "start", inputs=saved["inputs"])
        try:
            for position in range(saved["nextStep"], len(procedure["steps"])):
                step = procedure["steps"][position]
                if "judge" in step:
                    name = step["judge"]
                    if compiled and name in compiled["fixedDecisions"] and name not in saved.get("explicitDecisions", []):
                        from .manual_compiler import judged
                        if judged(saved["results"]) != compiled["fixedDecisionGuards"][name]:
                            saved["decisions"].pop(name, None)
                            saved.setdefault("compiledGuardEscalations", []).append(name)
                    if (name not in saved["decisions"] and chapter_data["judge"][name].get("kind") == "laya"
                            and name not in saved.get("layaJudgements", {})):
                        from .manual_laya_judge import answer as laya_answer  # LAYA first; the owner when it abstains
                        verdict = laya_answer(service.bus.root, data["id"], chapter, name, chapter_data["judge"][name], saved)
                        saved.setdefault("layaJudgements", {})[name] = verdict
                        if verdict["decision"]:
                            saved["decisions"][name] = verdict["decision"]
                            event("decision", decisions={name: verdict["decision"]}, by="laya")
                    if name not in saved["decisions"]:
                        held = saved.get("layaJudgements", {}).get(name)
                        saved.update(status="judge", judge={"id": name, **chapter_data["judge"][name], **({"laya": held} if held else {})}, nextStep=position)
                        persist()
                        event("judge", judge=saved["judge"])
                        return {"ok": True, **saved}
                elif not step.get("when") or saved["decisions"].get(step["when"]["judge"]) == step["when"]["option"]:
                    action = chapter_data["actions"][step["action"]]
                    arguments = resolve(step["args"], saved["inputs"], saved["results"], place)
                    Draft202012Validator(data["schemas"][action["schema"]]).validate(arguments)
                    saved["status"] = "executing"
                    persist()  # crash means reconciliation, never automatic mutation replay
                    output = unwrap(checked_action_output(registry, action["tool"],
                        dispatch(action["tool"], arguments, action_id=f"manual:{identity}:{position}")))
                    Draft202012Validator(action["returns"]).validate(output)
                    saved["results"][step["save"]] = output
                    event("action", step=position, action=step["action"], tool=action["tool"], result=output)
                    if step.get("check"):
                        check = chapter_data["checks"][step["check"]]
                        observed = unwrap(checked_action_output(registry, check["tool"],
                            dispatch(check["tool"], resolve(check["args"], saved["inputs"], saved["results"], place), action_id=f"manual:{identity}:check:{position}")))
                        passed = expect(observed, check["expect"], saved["inputs"], saved["results"], place)
                        receipt = {"step": position, "check": step["check"], "passed": passed, "observed": observed}
                        saved["checks"].append(receipt)
                        event("check", **receipt)
                        if not passed:
                            raise RuntimeError("Verifier failed: " + step["check"])
                saved.update(nextStep=position + 1, status="running")
                persist()
            saved["status"] = "completed"
            event("completed", decisions=saved["decisions"], checks=len(saved["checks"]))
        except Exception as exc:
            saved.update(status="failed", error=str(exc))
            event("failed", step=saved["nextStep"], error=str(exc))
            from .manual_recovery import recipes_for
            saved["recoveryRecipes"] = recipes_for(root, saved)
            if not saved["recoveryRecipes"]:
                saved["frontier"] = detected_frontier(service, data["id"], digest, "execution-failure", {"runId": identity, "chapter": chapter, "procedure": args["procedure"], "step": saved["nextStep"], "error": str(exc)})
        persist()
        return {"ok": saved["status"] == "completed", **saved, **({"recording": False} if live else {})}


def detected_frontier(service, identity, digest, reason, observed):
    from .manual_versions import quarantine
    patch = quarantine(service.bus.root / ".neyvia", identity, digest, reason, observed)
    return {"ok": False, "status": "frontier", "reason": reason, "patchId": patch["patchId"], "quarantined": True,
            "escalation": "Explorer or explicit reviewer needed; no hidden model call", "observed": observed}

@manual_call_context
def call(service, name, args, *, dispatcher=None, registry=None):
    root = service.bus.root / ".neyvia"
    root.mkdir(parents=True, exist_ok=True)
    if name in {"manual.compile", "manual.compiled", "manual.script.run"}:
        from .manual_compiler import compile_procedure, compiled_index, run_compiled
        if name == "manual.compiled":
            return compiled_index(service, args)
        registry, dispatch = context(service, dispatcher, registry)
        return compile_procedure(service, args, registry) if name == "manual.compile" else run_compiled(service, args, registry, dispatch)
    if name == "manual.project":
        from .manual_state import project
        return project(root, args)
    if name in {"manual.recovery.bind", "manual.recover"}:
        from .manual_recovery import call as recovery_call
        registry, dispatch = context(service, dispatcher, registry)
        return recovery_call(service, name, args, registry, dispatch)
    if name == "state":
        snapshot = service.bus.snapshot()
        page = service.broker().list_sessions(limit=2000, include_archived=False) if service.backend is not None else {"sessions": []}
        return {"ok": True, "project": snapshot.get("activeProject"), "pane": snapshot.get("pane"), "density": snapshot.get("density"), "transparency": snapshot.get("transparency", "everything"), "projects": snapshot.get("projects", {}), "sessions": snapshot.get("sessions", {}),
                "running": [row for row in page["sessions"] if row.get("status") in {"working", "waiting_approval", "waiting_input"}], "apps": {key[4:]: value for key, value in snapshot.items() if key.startswith("app:")}, "nextOffset": page.get("nextOffset"), "providerSessionsObserved": service.backend is not None}
    if name == "manual.index":
        return {"ok": True, **index(root)}
    if name == "manual.patches":
        from .state_recovery import each_record
        patches, unreadable = each_record(sorted((service.bus.root / ".neyvia/manual-patches").glob("*.json")), service.bus.root,
                                          "One saved change to a manual is damaged, so it is missing from the list. The others are there.")
        return {"ok": True, "patches": [row for row in patches if not args.get("id") or row.get("id") == args["id"]], **({"unreadable": unreadable} if unreadable else {})}
    if name == "manual.validate":
        registry, _ = context(service, dispatcher, registry)
        checked = [validate(get_manual(row["id"], root)[2], registry) for row in records() if not args.get("id") or row["id"] == args["id"]]
        if not checked:
            raise ValueError("Unknown manual ID")
        return {"ok": True, "manuals": checked}
    if name == "manual.load":
        return load(service, args, registry)
    record, digest, data = get_manual(args["id"], root)
    if name == "manual.versions":
        path = root / "manual-versions" / (data["id"] + ".json")
        return {"ok": True, "sha256": digest, **(json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"id": data["id"], "lineage": []})}
    if name == "manual.patch.apply":
        from .manual_versions import promote
        registry, _ = context(service, dispatcher, registry)
        with _LOCK, execution_lock(root):
            _, digest, data = get_manual(args["id"], root)
            return promote(root, args, digest, data, registry)
    if name == "manual.rollback":
        from .manual_versions import rollback
        with _LOCK, execution_lock(root):
            _, digest, _ = get_manual(args["id"], root)
            return rollback(root, args, digest)
    if name == "manual.demote":
        from .manual_versions import quarantine
        chapter, _, _ = chapter_entry(data, args["chapter"], "procedures", args["procedure"])
        from .manual_state import escape
        operations = [{"op": "remove", "path": "/chapters/" + escape(chapter) + "/procedures/" + escape(args["procedure"])}]
        return {"ok": True, **quarantine(root, data["id"], digest, args["reason"], {"obsoleteProcedure": args["procedure"]}, operations)}
    if name == "manual.frontier":
        from .manual_versions import quarantine
        patch = quarantine(root, data["id"], digest, args["note"], args["observed"], args.get("operations"))
        return {"ok": True, **patch}
    if name in {"manual.run", "manual.observe"}:
        registry, dispatch = context(service, dispatcher, registry)
        if name == "manual.run":
            return run(service, args, registry, dispatch)
        try:
            chapter, _, observer = chapter_entry(data, args.get("chapter"), "state", args["state"])
        except ValueError as exc:
            return detected_frontier(service, data["id"], digest, "unmapped-state", {"state": args["state"], "error": str(exc)})
        admit(data, registry, digest, chapter, "state", args["state"])
        if "scopeTools" in args:
            Draft202012Validator(SCOPE).validate(args["scopeTools"])
            if observer["tool"] not in args["scopeTools"]:
                raise PermissionError("Observer is outside the caller's nested-tool restriction")
        Draft202012Validator(observer["inputs"]).validate(args.get("inputs") or {})
        output = unwrap(checked_action_output(registry, observer["tool"],
            dispatch(observer["tool"], resolve(observer["args"], args.get("inputs") or {}, {}, getattr(registry, "root", None) or service.bus.root))))
        try:
            Draft202012Validator(observer["shape"]).validate(output)
        except Exception as exc:
            return detected_frontier(service, data["id"], digest, "observer-shape-drift", {"state": args["state"], "error": str(exc)[:1000]})
        from .manual_state import observe
        if data["id"] == "remote":
            return {"ok": True, "id": "remote", "chapter": chapter, "state": args["state"], "mode": "snapshot", "observed": output, "recording": False}
        with _LOCK, execution_lock(root):
            return observe(root, {"id": data["id"], "chapter": chapter, "state": args["state"], "sha256": digest}, output, args)
    raise ValueError("Unknown manual operation")


def _nearest(wanted, names):
    """The closest of ``names`` to what was asked: the same words, then a part of it, then a near spelling."""
    from difflib import get_close_matches
    flat = {re.sub(r"[^a-z0-9]+", "", name.lower()): name for name in names}
    asked = re.sub(r"[^a-z0-9]+", "", str(wanted).lower())
    part = [name for key, name in flat.items() if asked and (asked in key or len(key) > 3 and key in asked)]
    near = get_close_matches(asked, flat, 1, 0.7)
    return flat.get(asked) or (min(part, key=len) if part else flat[near[0]] if near else None)


def _manual_id(wanted):
    """(manual id, note): CL layer names and near misses open the manual they mean."""
    from .cl.protocol import MANUAL_ALIASES
    names = [row["id"] for row in records()]
    if wanted in names:
        return wanted, ""
    asked = str(wanted).strip().removeprefix("neyvia.")
    if not asked:
        raise ValueError("manual.load needs a manual id; neyvia.manual.index lists them")
    family = asked.split(".")[0]
    found = next((name for name in (asked, MANUAL_ALIASES.get(asked), family, MANUAL_ALIASES.get(family)) if name in names),
                 None) or _nearest(asked, names)
    if found is None:
        from .tool_intent import rank
        near = [row["name"] for row in rank([{"name": row["id"], "description": row["description"]} for row in records()], asked, 5)]
        raise ValueError("No manual is called " + json.dumps(asked) + ". Closest: " + ", ".join(near or names[:5])
                         + ". neyvia.manual.index lists all " + str(len(names)) + ".")
    return found, "No manual is called " + json.dumps(asked) + "; opened " + found + "."


_TEXTS: dict = {}


def _chapter_text(data, digest, chapter, version, marks, registry):
    """The rendered chapter with its marks after the title, kept per manual version and tool classes."""
    tools = {row["tool"] for row in data["chapters"][chapter]["actions"].values()}
    classes = {tool: registry._specs[tool].mutability_class for tool in sorted(tools) if tool in registry._specs}
    key = (data["id"], digest, chapter, version, marks, tuple(classes.items()))
    if key not in _TEXTS:
        from .cl.manuals import render_chapter
        text = render_chapter(data["chapters"][chapter], data["schemas"], layer=data["id"], source_version=version,
                              tool_metadata={name: {"mutability_class": value} for name, value in classes.items()})
        pragma, title, body = text.split("\n", 2)
        if len(_TEXTS) >= 256:
            _TEXTS.pop(next(iter(_TEXTS)))
        _TEXTS[key] = "\n".join([pragma, title, *marks, body])
    return _TEXTS[key]


def load(service, args, registry=None):
    """One chapter, always: a wrong chapter or manual name opens the nearest and says so, a tool that changed since
    marks its own entries and nothing else, and the page size is clamped instead of refused (15 Dec: 35 of 40 failed
    reads were one of these). Proof contracts come only with proofs=true: "neyvia" overview was 2,254 characters of
    manual under 75,588 of them."""
    root = service.bus.root / ".neyvia"
    identity, note = _manual_id(args["id"])
    record, digest, data = get_manual(identity, root)
    names, asked = list(data["chapters"]), args.get("chapter")
    first = "overview" if "overview" in names else names[0]
    chapter = asked if asked in names else (_nearest(asked, names) if asked and asked != "overview" else None) or first
    if asked and chapter != asked:
        note += (" " if note else "") + identity + " has no chapter " + json.dumps(asked, ensure_ascii=False) + "; opened " + chapter + "."
    offset, limit = args.get("offset") or 0, args.get("maxChars") or 8000
    if type(offset) is not int or offset < 0 or type(limit) is not int:
        raise ValueError("offset and maxChars are whole numbers; offset starts at 0")
    limit = max(512, min(20000, limit))
    registry = registry or live_registry(service.bus.root)
    try:
        changed, problem = drifted(data, registry, digest), ""
    except (ValueError, KeyError) as exc:
        changed, problem = [], str(exc)[:300]
    here = [row for row in changed if row["chapter"] == chapter]
    marks = tuple(dict.fromkeys("F " + (row.get("tool") or identity + "." + row["name"]) + " changed since this was written: " + row["problem"]
                                + ("; neyvia.tools.describe(name=" + json.dumps(row["tool"]) + ") has its arguments now" if row.get("tool") else "")
                                for row in here if row["section"] != "procedures" or not any(other["problem"] == row["problem"]
                                                                                             and other["section"] != "procedures" for other in here)))
    text = _chapter_text(data, digest, chapter, "1.1" if record.get("clSource") else "1.0", marks, registry)
    contracts = (data.get("proofs") or {}).get("contracts", [])
    if args.get("proofs"):
        text += "".join("-- @proof " + json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n" for row in contracts)
    end = min(len(text), offset + limit)
    stopped = sorted({row["name"] for row in changed if row["section"] == "procedures"})
    return {"ok": True, "id": identity, "chapter": chapter, **({"note": note} if note else {}),
            **({"chapters": names} if asked != chapter or chapter == first else {}),
            "grounded": not changed and not problem, **({"groundingProblem": problem} if problem else {}),
            **({"changedTools": sorted({row["tool"] for row in changed if row.get("tool")}), "cannotRun": stopped[:20]} if changed else {}),
            "path": record["path"], "sha256": digest, "text": text[offset:end], "offset": offset, "truncated": end < len(text),
            "nextOffset": end if end < len(text) else None}
