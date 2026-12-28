"""Scoped manual revisions: quarantined JSON patches, explicit promotion and lineage."""
from __future__ import annotations
import copy
import hashlib
import json
import re
import uuid
import threading
from contextvars import ContextVar
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from .durability import atomic_write_json
from .manual_state import pointer

_SESSION = ContextVar("manual_version_session", default="")
_LATEST = ContextVar("manual_version_latest", default=False)
_PIN_LOCK = threading.RLock()
_PIN_CACHE = {}


def _pin_stamp(path):
    state = path.stat()
    return state.st_mtime_ns, state.st_ctime_ns, state.st_size, state.st_ino


def _read_pin(path):
    """Cache only integrity-checked immutable documents, never session authority. The cache keeps the checked text and
    each reader parses its own copy: a deep copy of a 700 KB pinned manual took 25 ms, parsing it 8 ms (18 Dec)."""
    stamp = _pin_stamp(path)
    cached = _PIN_CACHE.get(path)
    if cached and cached[0] == stamp:
        return json.loads(cached[1])
    text = path.read_text(encoding="utf-8")
    saved = json.loads(text)
    if saved["snapshotSha256"] != hashlib.sha256(_canonical(saved["data"])).hexdigest():
        raise ValueError("Pinned manual integrity check failed")
    if stamp == _pin_stamp(path):
        if len(_PIN_CACHE) >= 512:
            _PIN_CACHE.pop(next(iter(_PIN_CACHE)))
        _PIN_CACHE[path] = (stamp, text, saved.get("sources"))
    return saved


def _pin_sources(path):
    """A pin's sources, from the same cache. Every tool call parsed each pinned manual a second time (up to 700 KB) only
    to read these few lines (18 Dec)."""
    stamp = _pin_stamp(path)
    cached = _PIN_CACHE.get(path)
    if not (cached and cached[0] == stamp):
        try:
            _read_pin(path)
        except ValueError:
            return json.loads(path.read_text(encoding="utf-8")).get("sources")  # as before: sources are read unchecked
        cached = _PIN_CACHE.get(path)
    if cached and cached[0] == stamp:
        return copy.deepcopy(cached[2])
    return json.loads(path.read_text(encoding="utf-8")).get("sources")


@contextmanager
def session_scope(identity):
    token = _SESSION.set(str(identity or ""))
    try:
        yield
    finally:
        _SESSION.reset(token)


@contextmanager
def latest_scope():
    token = _LATEST.set(True)
    try:
        yield
    finally:
        _LATEST.reset(token)


def version_context(method):
    """Scope comes from the admitted gateway, never from a tool's arguments."""
    @wraps(method)
    def wrapped(owner, *args, **kwargs):
        gateway = getattr(owner, "gateway", owner)
        with session_scope(gateway.work_scope):
            return method(owner, *args, **kwargs)
    return wrapped


ACCESS = ("read-only", "workspace", "full-access")
# Tools that run other tools, or start or tell something with the calling chat's own rights. In a step another chat wrote they
# would lend that chat the rights of whoever runs the procedure.
_ACTS_FOR_CALLER = ("neyvia.cl", "neyvia.program.", "neyvia.autopilot.", "neyvia.efficiency.", "neyvia.permissions.",
                    "neyvia.timer.", "neyvia.watch.", "neyvia.job.", "neyvia.workflow.", "neyvia.message", "neyvia.agents.",
                    "neyvia.team.")


def calling_access():
    """The access of the chat whose tool call this is, set by its gateway or its routine and never read from arguments; "" when
    nobody said."""
    from .neyvia_workflows import CALLING_ACCESS
    access = CALLING_ACCESS.get()
    return access if access in ACCESS else ""


def _part(data, chapter, section, name):
    """The fingerprint of one procedure with every action, check and choice it uses, or of one observer: what it does,
    wherever and in whichever version of the manual it is written."""
    rows = data["chapters"][chapter]
    row = rows[section][name]
    used = {} if section == "state" else {
        kind: {step[key]: rows[kind][step[key]] for step in row["steps"] if step.get(key)}
        for kind, key in (("actions", "action"), ("checks", "check"), ("judge", "judge"))}
    return hashlib.sha256(_canonical([section, row, used])).hexdigest()


def _parts(data):
    return {(chapter, section, name): _part(data, chapter, section, name) for chapter, rows in data["chapters"].items()
            for section in ("procedures", "state") for name in rows[section]}


def _limits(root, identity):
    """What changed procedures and observers of this manual may do at most: {fingerprint: access of the chat that wrote it}.
    A procedure that is not named came with Neyvia. Changes from before this was kept count as a Workspace chat's."""
    path = Path(root) / "manual-versions" / (identity + ".json")
    if not path.exists():
        return {}
    from .neyvia_manuals import get_manual
    history = json.loads(path.read_text(encoding="utf-8"))
    shipped = set(_parts(get_manual(identity)[2]).values())  # what comes with Neyvia stays free, also when a chat wrote it again
    if "limits" in history or not history["lineage"]:
        return {part: access for part, access in (history.get("limits") or {}).items() if part not in shipped}
    saved = {entry[key] for entry in history["lineage"] for key in ("sha256", "parentArtifactSha256") if entry.get(key)}
    parts = {digest: set(_parts(json.loads((path.parent / identity / (digest + ".json")).read_text(encoding="utf-8"))).values())
             for digest in saved}
    first = parts[history["lineage"][0]["parentArtifactSha256"]]
    return dict.fromkeys(set().union(*parts.values()) - first - shipped, "workspace")


def _written(limits, before, after, access):
    """The limits after this change: a procedure it adds gets the writer's access, one it changes the lower of both."""
    old, limits = _parts(before), dict(limits)
    own = set(old.values()) - set(limits)
    for key, part in _parts(after).items():
        if part in own or part in old.values() and old.get(key) == part:
            continue
        earlier = limits.get(old[key], "full-access") if key in old else "full-access"
        given = min(access, earlier, key=ACCESS.index)
        limits[part] = max(given, limits.get(part, given), key=ACCESS.index)
    return limits


def _beyond(tool, args, access, registry):
    """Whether a step does more than a chat with this access may have done for it."""
    from .cl.frontier_effects import readonly
    from .native_access import WORKSPACE_MUTATION_TOOLS, argument_refusal, changes_when_read_only, control_path_refusal
    from .tool_doors import door_of
    if door_of(tool) or tool.startswith(_ACTS_FOR_CALLER):
        return True
    looks, spec = readonly(tool, args), registry._specs.get(tool)
    kind = str(getattr(spec, "mutability_class", "") or "none")
    if looks or looks is None and (kind == "read" or kind == "none" and not changes_when_read_only(tool, args)):
        return False
    if access != "workspace" or tool not in WORKSPACE_MUTATION_TOOLS:
        return True
    return bool(argument_refusal(tool, args) or control_path_refusal(registry.root, tool, args))


def _limit(root, name, args):
    """The access of the chat that wrote what this manual call runs."""
    from .neyvia_manuals import chapter_entry, get_manual
    limit = "full-access"
    if name in {"manual.run", "manual.script.run"} and re.fullmatch(r"[a-f0-9]{32}", str(args.get("runId") or "")):
        # The chat that began this paused run chose its inputs.
        begun = json.loads((root / "manual-runs" / (args["runId"] + ".json")).read_text(encoding="utf-8")).get("access")
        limit = begun if begun in ACCESS else limit
    if name == "manual.recover":
        # The chat that tied this recovery to the failure also chose its inputs.
        args = json.loads((root / "manual-recoveries" / (args["recipeId"] + ".json")).read_text(encoding="utf-8"))
        limit = args.get("access") if args.get("access") in ACCESS else "workspace"
    elif name == "manual.script.run":
        args = json.loads((root / "manual-scripts" / (args["scriptId"] + ".json")).read_text(encoding="utf-8"))
    data = get_manual(args["id"], root)[2]
    section, wanted = ("state", args["state"]) if name == "manual.observe" else ("procedures", args["procedure"])
    chapter = chapter_entry(data, args.get("chapter"), section, wanted)[0]
    return min(limit, procedure_limit(root, data, chapter, wanted, section), key=ACCESS.index)


def step_refusal(runner, limit, tool, args, registry):
    """Why this step of a procedure does not run for this caller, or "". ``limit`` is the access of the chat that wrote it."""
    if ACCESS.index(runner) <= ACCESS.index(limit) or not _beyond(tool, args or {}, limit, registry):
        return ""
    return (tool + " did not run. A chat with " + {"workspace": "Workspace", "read-only": "read-only"}[limit] + " access wrote or "
            "changed this procedure or chose its inputs, so its steps do no more than that chat may. If the step is right, make this call yourself, "
            "outside the procedure.")


def procedure_limit(root, data, chapter, name, section="procedures"):
    """The access of the chat that wrote or changed this procedure; "full-access" for what came with Neyvia."""
    return _limits(root, data["id"]).get(_part(data, chapter, section, name), "full-access")


def _held(root, name, args, dispatch, registry):
    """A procedure a chat wrote or changed never does more for the next caller than the chat that wrote it could do itself."""
    runner, known = calling_access() or "full-access", []

    def step(tool, arguments, action_id=""):
        if not known:  # asked at the first step, when the run holds the manual's lock: nobody can change it any more
            known.append(_limit(root, name, args))
        refused = step_refusal(runner, known[0], tool, arguments, registry)
        if refused:
            raise PermissionError(refused)
        return dispatch(tool, arguments, **({"action_id": action_id} if action_id else {}))
    return step


def _remember_access(root, name, args, result):
    """Keep whose inputs a run has that stopped at a choice: the chat that goes on with it did not write them."""
    if not isinstance(result, dict) or result.get("status") != "judge" or args.get("runId") and name != "manual.recover":
        return
    path = root / "manual-runs" / (str(result.get("runId")) + ".json")
    if not path.is_file():
        return  # a remote manual keeps no runs
    access = calling_access() or "full-access"
    if name == "manual.recover":
        access = min(access, _limit(root, name, args), key=ACCESS.index)
    result["access"] = access
    atomic_write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "access": access})


def manual_call_context(method):
    @wraps(method)
    def wrapped(service, name, args, **kwargs):
        if name in {"manual.run", "manual.observe", "manual.script.run", "manual.recover"}:
            from .neyvia_manuals import context
            registry, dispatch = context(service, kwargs.get("dispatcher"), kwargs.get("registry"))
            kwargs.update(registry=registry, dispatcher=_held(service.bus.root / ".neyvia", name, args, dispatch, registry))
        if name in {"manual.versions", "manual.patch.apply", "manual.rollback", "manual.frontier", "manual.demote", "manual.patches"}:
            with latest_scope():
                return method(service, name, args, **kwargs)
        result = method(service, name, args, **kwargs)
        if name in {"manual.run", "manual.script.run", "manual.recover"}:
            _remember_access(service.bus.root / ".neyvia", name, args, result)
        return result
    return wrapped


def _canonical(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def session_manual(root, identity, digest=None, data=None, sources=None):
    session = _SESSION.get()
    if not session or _LATEST.get():
        return None
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", identity):
        raise ValueError("Invalid manual identity")
    directory = Path(root) / "manual-session-pins" / hashlib.sha256(session.encode()).hexdigest()
    path = directory / (identity + ".json")
    # Pins are atomically published and never mutated in place. Readers need
    # the cross-process lock only to create one, not on every warm turn.
    with _PIN_LOCK:
        if path.exists():
            saved = _read_pin(path)
            return saved["sha256"], saved["data"]
    if data is None and not path.exists():
        return None
    directory.mkdir(parents=True, exist_ok=True)
    from .harness_jobs import _exclusive_job_lock
    with _PIN_LOCK, _exclusive_job_lock(directory / "pins.lock"):
        if path.exists():
            saved = _read_pin(path)
            return saved["sha256"], saved["data"]
        if data is None:
            return None
        saved = {"id": identity, "sha256": digest, "data": data, "sources": sources,
                 "snapshotSha256": hashlib.sha256(_canonical(data)).hexdigest()}
        atomic_write_json(path, saved)
        return digest, copy.deepcopy(data)


def binding_sources(root, identity, source_digest, artifact_digest):
    session = _SESSION.get()
    if session and not _LATEST.get():
        path = Path(root) / "manual-session-pins" / hashlib.sha256(session.encode()).hexdigest() / (identity + ".json")
        if path.exists():
            sources = _pin_sources(path)
            if sources:
                return sources
    return {"sourceSha256": source_digest, "artifactSha256": artifact_digest}


def pinned_index(root, rows):
    if root is None or not _SESSION.get() or _LATEST.get():
        return rows
    selected = []
    for identity, description, chapters in rows:
        saved = session_manual(root, identity)
        selected.append((identity, description, tuple(saved[1]["chapters"]) if saved else chapters))
    return selected


def pinned_binding(root, binding):
    selected = session_manual(root, binding["manual"])
    return selected is not None and selected[0] == binding["manualSha256"]


def rollback(root, args, digest):
    """CAS only the active pointer; snapshots and every session pin survive."""
    if args.get("expectedSha256") != digest:
        raise ValueError("Rollback base changed; read current versions")
    if not args.get("reviewer", "").strip() or not args.get("reason", "").strip():
        raise ValueError("Rollback requires reviewer and reason")
    target = args["sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", target):
        raise ValueError("Invalid rollback SHA")
    history_path = root / "manual-versions" / (args["id"] + ".json")
    history = json.loads(history_path.read_text(encoding="utf-8"))
    known = {entry.get(key) for entry in history["lineage"] for key in ("sha256", "parentSha256", "parentArtifactSha256")}
    if target not in known:
        raise ValueError("Rollback target is not in this manual's lineage")
    # Original CL hashes name source bytes, not JSON. Resolve their recorded
    # executable artifact identity without claiming the byte streams agree.
    artifact = next((e["parentArtifactSha256"] for e in history["lineage"]
                     if e.get("parentSha256") == target and e.get("parentArtifactSha256")), target)
    raw = (root / "manual-versions" / args["id"] / (artifact + ".json")).read_bytes()
    if hashlib.sha256(raw).hexdigest() != artifact:
        raise ValueError("Rollback artifact integrity check failed")
    json.loads(raw)
    entry = {"sha256": artifact, "parentSha256": digest, "rollbackOf": target,
             "reviewer": args["reviewer"], "reason": args["reason"]}
    history.update(sha256=artifact, lineage=history["lineage"] + [entry])
    atomic_write_json(history_path, history)
    return {"ok": True, "id": args["id"], **entry, "existingSessions": "retain their pins"}


def revision(root, identity, digest, data):
    path = root / "manual-versions" / (identity + ".json")
    if not path.exists():
        return digest, data
    saved = json.loads(path.read_text(encoding="utf-8"))
    raw = (root / "manual-versions" / identity / (saved["sha256"] + ".json")).read_bytes()
    if hashlib.sha256(raw).hexdigest() != saved["sha256"]:
        raise ValueError("Manual revision integrity check failed")
    return saved["sha256"], json.loads(raw)


def apply_operations(data, operations):
    """Deliberately bounded RFC 6902 subset; never executes source or expressions."""
    result = copy.deepcopy(data)
    if not isinstance(operations, list) or not 1 <= len(operations) <= 100:
        raise ValueError("Patch requires 1..100 operations")
    for op in operations:
        if op.get("op") not in {"test", "add", "remove", "replace"}:
            raise ValueError("Supported patch operations: test/add/remove/replace")
        path = op.get("path", "")
        if not path.startswith("/chapters/"):
            raise ValueError("Patches are scoped to chapter content")
        parent_path, _, key = path.rpartition("/")
        key = key.replace("~1", "/").replace("~0", "~")
        parent = pointer(result, parent_path)
        if op["op"] == "test":
            if pointer(result, path) != op["value"]:
                raise ValueError("Patch test precondition failed")
            continue
        if isinstance(parent, list):
            index = len(parent) if key == "-" and op["op"] == "add" else int(key)
            if index < 0 or index > len(parent) or (op["op"] != "add" and index == len(parent)):
                raise ValueError("Patch array index outside bounds")
            if op["op"] == "add":
                parent.insert(index, copy.deepcopy(op["value"]))
            elif op["op"] == "remove":
                del parent[index]
            else:
                parent[index] = copy.deepcopy(op["value"])
        else:
            if op["op"] in {"replace", "remove"} and key not in parent:
                raise ValueError("Patch target must exist")
            if op["op"] == "remove":
                del parent[key]
            else:
                parent[key] = copy.deepcopy(op["value"])
    return result


def quarantine(root, identity, digest, note, observed, operations=None):
    patch = {"patchId": uuid.uuid4().hex, "id": identity, "baseSha256": digest, "status": "quarantined", "note": note,
             "observed": observed, "operations": operations or [], "promotion": "manual.patch.apply requires explicit approval, reviewer, evidence and current base hash."}
    atomic_write_json(root / "manual-patches" / (patch["patchId"] + ".json"), patch)
    return patch


def promote(root, args, digest, data, registry):
    from .neyvia_manuals import validate, get_manual, REPO
    if args.get("approved") is not True or not str(args.get("reviewer", "")).strip() or not args.get("evidence"):
        raise PermissionError("Explicit approval, reviewer and evidence are required")
    if not re.fullmatch(r"[a-f0-9]{32}", args["patchId"]):
        raise ValueError("Invalid patch ID")
    path = root / "manual-patches" / (args["patchId"] + ".json")
    patch = json.loads(path.read_text(encoding="utf-8"))
    if patch["id"] != args["id"] or patch["status"] != "quarantined" or patch["baseSha256"] != digest or args["expectedSha256"] != digest:
        raise ValueError("Patch must be quarantined and bound to the current manual hash")
    candidate = apply_operations(data, patch["operations"])
    validate(candidate, registry)
    raw = (json.dumps(candidate, ensure_ascii=False, indent=2) + "\n").encode()
    new_digest = hashlib.sha256(raw).hexdigest()
    folder = root / "manual-versions" / args["id"]
    from .durability import atomic_write_bytes, atomic_write_text
    record, original_source_sha, original_data = get_manual(args["id"])
    if digest == original_source_sha:
        # The initial manual may be authored in CL while its executable
        # artifact is JSON. They are different byte streams and must retain
        # their own hashes; a JSON file cannot honestly be named by CL SHA.
        source_path = REPO / record.get("clSource", record["path"])
        source_raw = source_path.read_bytes()
        artifact_raw = (REPO / record["path"]).read_bytes()
        if (hashlib.sha256(source_raw).hexdigest() != digest
                or json.loads(artifact_raw) != data or original_data != data):
            raise ValueError("Cannot preserve original manual source and executable bytes")
        if record.get("clSource"):
            source_copy = folder / (digest + ".cl")
            if source_copy.exists():
                if source_copy.read_bytes() != source_raw:
                    raise ValueError("Preserved manual source differs from current CL bytes")
            else:
                atomic_write_bytes(source_copy, source_raw)
    else:
        artifact_raw = (folder / (digest + ".json")).read_bytes()
        if hashlib.sha256(artifact_raw).hexdigest() != digest or json.loads(artifact_raw) != data:
            raise ValueError("Current manual version bytes do not match the selected base")
    parent_artifact_sha = hashlib.sha256(artifact_raw).hexdigest()
    artifact_copy = folder / (parent_artifact_sha + ".json")
    if artifact_copy.exists():
        if artifact_copy.read_bytes() != artifact_raw:
            raise ValueError("Preserved manual artifact differs from current bytes")
    else:
        atomic_write_bytes(artifact_copy, artifact_raw)
    atomic_write_text(folder / (new_digest + ".json"), raw.decode())
    history_path = root / "manual-versions" / (args["id"] + ".json")
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else {"id": args["id"], "lineage": []}
    demoted = [chapter + "/" + name for chapter, row in data["chapters"].items() for name in row["procedures"]
               if chapter not in candidate["chapters"] or name not in candidate["chapters"][chapter]["procedures"]]
    access = calling_access() or "workspace"
    limits = _written(_limits(root, args["id"]), data, candidate, access)
    entry = {"sha256": new_digest, "parentSha256": digest, "parentArtifactSha256": parent_artifact_sha,
             "patchId": patch["patchId"], "reviewer": args["reviewer"],
             "evidence": args["evidence"], "demoted": demoted, "grounded": True}
    history.update(sha256=new_digest, lineage=history["lineage"] + [entry], limits=limits)
    atomic_write_json(history_path, history)
    patch.update(status="promoted", promotedSha256=new_digest)
    atomic_write_json(path, patch)
    return {"ok": True, "id": args["id"], **entry, "scope": "selected workspace only",
            **({"runsWith": "At most " + access + " access, whoever runs it: the access of the chat that wrote it."}
               if access != "full-access" else {})}


def main():
    """Maintainer CLI for the existing workspace stores, usable via terminal.exec."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Neyvia workspace, not its .neyvia directory")
    parser.add_argument("operation", choices=["manual-status", "manual-rollback", "tool-status", "tool-rollback"])
    parser.add_argument("id")
    parser.add_argument("--sha")
    parser.add_argument("--expected-sha")
    parser.add_argument("--reviewer")
    parser.add_argument("--reason")
    args = parser.parse_args()
    if args.operation.startswith("tool-"):
        from .tool_factory import AuthoredToolStore, _safe_id
        from .program_tools import _tool_digest, rollback_authored
        store = AuthoredToolStore(args.root)
        identity = _safe_id(args.id)
        if args.operation == "tool-status":
            tool = store.describe(identity)
            directory = store.directory / "versions" / identity
            value = {"toolId": identity, "sha256": _tool_digest(tool), "version": tool["version"],
                     "versions": [{"sha256": path.stem, "version": json.loads(path.read_text(encoding="utf-8"))["version"]}
                                  for path in sorted(directory.glob("*.json"))]}
        else:
            if not all([args.sha, args.expected_sha, args.reviewer, args.reason]):
                parser.error("rollback requires --sha, --expected-sha, --reviewer and --reason")
            value = rollback_authored(store, identity, args.sha, args.expected_sha, reviewer=args.reviewer, reason=args.reason)
    else:
        from .neyvia_manuals import get_manual, execution_lock
        root = args.root.resolve() / ".neyvia"
        root.mkdir(parents=True, exist_ok=True)
        with execution_lock(root), latest_scope():
            _, digest, _ = get_manual(args.id, root)
            if args.operation == "manual-status":
                path = root / "manual-versions" / (args.id + ".json")
                value = {"id": args.id, "sha256": digest, **(json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"lineage": []})}
            else:
                if not all([args.sha, args.expected_sha, args.reviewer, args.reason]):
                    parser.error("rollback requires --sha, --expected-sha, --reviewer and --reason")
                value = rollback(root, {"id": args.id, "sha256": args.sha, "expectedSha256": args.expected_sha,
                                        "reviewer": args.reviewer, "reason": args.reason}, digest)
    print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
