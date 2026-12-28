"""Provider-independent program calls through the caller's existing gateway."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from contextvars import ContextVar, copy_context
from functools import wraps

ACTIVE = ContextVar("neyvia_program_active", default=False)


def _tool_digest(tool):
    from .capability_contracts import canonical_hash
    return canonical_hash({k: v for k, v in tool.items() if k not in {"updatedAt", "path", "manifestHash"}})


def retain_authored(store, tool):
    """Publish an immutable declarative tool version without deleting parents."""
    from .durability import atomic_write_json
    from .harness_jobs import _exclusive_job_lock
    directory = store.directory / "versions" / tool["toolId"]
    directory.mkdir(parents=True, exist_ok=True)
    target = store._target(tool["toolId"])
    with _exclusive_job_lock(directory / "publish.lock"):
        candidates = [tool]
        if target.exists():
            candidates.insert(0, json.loads(target.read_text(encoding="utf-8")))
        for candidate in candidates:
            digest = _tool_digest(candidate)
            version = str(candidate["version"])
            for path in directory.glob("*.json"):
                saved = json.loads(path.read_text(encoding="utf-8"))
                if str(saved["version"]) == version and _tool_digest(saved) != digest:
                    raise ValueError("An authored tool version is immutable; bump version before changing its manifest")
            path = directory / (digest + ".json")
            if not path.exists():
                atomic_write_json(path, candidate)
        atomic_write_json(target, tool)


def versioned_catalog(method):
    @wraps(method)
    def wrapped(store):
        result = method(store)
        from .manual_versions import _SESSION, _LATEST
        session = _SESSION.get()
        if not session or _LATEST.get():
            return result
        from .durability import atomic_write_json
        from .harness_jobs import _exclusive_job_lock
        directory = store.directory / "session-pins" / hashlib.sha256(session.encode()).hexdigest()
        directory.mkdir(parents=True, exist_ok=True)
        with _exclusive_job_lock(directory / "pins.lock"):
            tools = []
            for tool in result["tools"]:
                path = directory / (tool["toolId"] + ".json")
                if not path.exists():
                    atomic_write_json(path, {"sha256": _tool_digest(tool), "tool": tool})
                saved = json.loads(path.read_text(encoding="utf-8"))
                if _tool_digest(saved["tool"]) != saved["sha256"]:
                    raise ValueError("Pinned authored tool integrity check failed")
                tools.append(saved["tool"])
            present = {tool["toolId"] for tool in tools}
            for path in directory.glob("*.json"):
                saved = json.loads(path.read_text(encoding="utf-8"))
                if _tool_digest(saved["tool"]) != saved["sha256"]:
                    raise ValueError("Pinned authored tool integrity check failed")
                if saved["tool"]["toolId"] not in present:
                    tools.append(saved["tool"])
        return {**result, "tools": tools, "versionPolicy": "session-pinned declarative manifests; external executables and remote MCP servers are not archived"}
    return wrapped


def rollback_authored(store, tool_id, sha256, expected_sha256, *, reviewer="", reason=""):
    """Owner command path; caller must already hold workspace-write authority."""
    from .tool_factory import _safe_id
    from .harness_jobs import _exclusive_job_lock
    from .durability import atomic_write_json
    tool_id = _safe_id(tool_id)
    if not re.fullmatch(r"[a-f0-9]{64}", sha256):
        raise ValueError("Invalid authored tool SHA")
    directory = store.directory / "versions" / tool_id
    with _exclusive_job_lock(directory / "publish.lock"):
        current = json.loads(store._target(tool_id).read_text(encoding="utf-8"))
        if _tool_digest(current) != expected_sha256:
            raise ValueError("Authored tool rollback base changed")
        tool = json.loads((directory / (sha256 + ".json")).read_text(encoding="utf-8"))
        if _tool_digest(tool) != sha256 or tool["toolId"] != tool_id:
            raise ValueError("Authored tool rollback identity mismatch")
        atomic_write_json(store._target(tool_id), tool)
        history_path = directory / "rollback-history.jsonl"
        with history_path.open("a", encoding="utf-8") as handle:
            from .capability_contracts import utc_now
            handle.write(json.dumps({"sha256": sha256, "parentSha256": expected_sha256, "at": utc_now(),
                                     "reviewer": reviewer, "reason": reason}) + "\n")
        store._catalog_cache = None
    return {"ok": True, "toolId": tool_id, "sha256": sha256, "parentSha256": expected_sha256,
            "existingSessions": "retain their pins"}

NAME = "neyvia.program.run"
JOURNEY_NAME = "neyvia.program.journey"
JOURNEY_SCHEMA = {"type": "object", "properties": {
    "url": {"type": "string", "maxLength": 2048},
    "runId": {"type": "string", "pattern": "^journey-[a-f0-9]{32}$"},
    "waitFor": {"type": "string", "maxLength": 500}}, "additionalProperties": False}


def journey_spec(spec_type):
    return spec_type(name=JOURNEY_NAME, category="neyvia", input_schema=JOURNEY_SCHEMA, mutability_class="read",
        description="Reusable fresh manual discovery → real Ask card → saved owner answer → Preview PNG journey. "
        "Start with url; stop at waiting_input and resume the returned runId after the person answers the card. "
        "Never accepts an answer from the model. Returns exact receipts and limits; does not launch another model.")


def journey_status_spec(spec_type):
    return spec_type(name=JOURNEY_NAME + ".status", category="neyvia", mutability_class="read",
        description="Read this chat's saved journey without replay; verify completed PNG bytes against its receipt.",
        input_schema={"type": "object", "properties": {"runId": JOURNEY_SCHEMA["properties"]["runId"]}, "required": ["runId"], "additionalProperties": False})


def _journey_png(gateway, capture):
    path = Path(capture["path"]).resolve()
    directory = (gateway.native.root / ".agent_control/mission_artifacts/native_tools/screenshots").resolve()
    if not path.is_relative_to(directory):
        raise ValueError("Journey capture must be a managed screenshot")
    raw = path.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(raw).hexdigest() != capture["sha256"]:
        raise ValueError("PNG bytes differ from the capture receipt")


def journey_status(gateway, args):
    identity = args["runId"]
    if not re.fullmatch(r"journey-[a-f0-9]{32}", identity):
        raise ValueError("Invalid journey identity")
    path = gateway.work_root / ".agent_control/programs/journeys" / (identity + ".json")
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not gateway.work_scope or saved["session"] != gateway.work_scope:
        raise PermissionError("Journey belongs to another chat")
    if saved["status"] == "completed":
        from .neyvia_manuals import unwrap
        try:
            capture = unwrap(saved["steps"]["capture"])
            _journey_png(gateway, capture)
        except (OSError, ValueError, KeyError) as exc:
            return {**saved, "ok": False, "status": "stale", "error": str(exc)}
    return saved


def journey(gateway, args):
    """A resumable product operation over the existing manual, Ask and capture paths."""
    import copy
    import urllib.parse
    from .durability import atomic_write_json
    from .harness_jobs import _exclusive_job_lock
    from .agent_questions import question_root, request_question, list_questions
    from .neyvia_manuals import unwrap
    session = gateway.work_scope
    if not session:
        return {"ok": False, "status": "blocked", "reason": "Journey requires an admitted chat session"}
    identity = args.get("runId") or "journey-" + uuid.uuid4().hex
    if not re.fullmatch(r"journey-[a-f0-9]{32}", identity):
        raise ValueError("Invalid journey identity")
    directory = gateway.work_root / ".agent_control" / "programs" / "journeys"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (identity + ".json")
    with _exclusive_job_lock(directory / (identity + ".lock")):
        if args.get("runId"):
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved["session"] != session or any(key in args and args[key] != saved[key] for key in ("url", "waitFor")):
                raise PermissionError("Resume requires the original chat, URL and selector")
        else:
            url = str(args.get("url") or "").strip()
            if urllib.parse.urlparse(url).scheme not in {"http", "https"}:
                raise ValueError("Start with the current Preview's http(s) URL")
            saved = {"schema": "neyvia.tool-journey.v1", "runId": identity, "session": session,
                     "url": url, "waitFor": args.get("waitFor", ""), "ok": False, "status": "preparing",
                     "receiptPath": str(path), "steps": {},
                     "limits": ["Caller model/provider is not independently attested; this tool never selects or launches one.",
                         "Ask answer is read from the durable owner question store; click versus typed input is not attested.",
                         "HTTP inspection is static text. PNG capture does not prove the model viewed the image or the page is fully hydrated.",
                         "No universal provider, semantic search, design-quality or whole-product acceptance is implied."]}
            atomic_write_json(path, saved)
        if saved["status"] == "completed":
            return journey_status(gateway, {"runId": identity})
        try:
            if "discovery" not in saved["steps"]:
                manual = unwrap(gateway.call_native("neyvia.manual.load", {"id": "program-calling", "chapter": "overview", "maxChars": 20000}))
                if manual.get("ok") is False or "preview.screenshot" not in manual.get("text", ""):
                    raise RuntimeError("Capture tool was not found in the live design manual")
                saved["steps"]["discovery"] = {"manualId": "program-calling", "chapter": "overview", "sha256": manual["sha256"],
                    "tool": gateway.describe("preview.screenshot")}
                atomic_write_json(path, saved)
            qroot = question_root(gateway.work_root)
            if "questionId" not in saved:
                question = request_question(qroot, session, "Which Preview size should I capture? [" + identity + "]",
                    ["Desktop (1440 px)", "Phone (390 px)"],
                    "Reusable tool journey: your choice determines the next capture. " + saved["url"],
                    conversation_id=os.environ.get("NEYVIA_PROOF_CONVERSATION_ID", session),
                    across_turns=True)  # the agent stops its turn and resumes this journey on the answer
                saved["questionId"] = question["questionId"]
                saved["steps"]["ask"] = question
            answers = list_questions(qroot, session, pending_only=False)
            question = next((q for q in answers if q["questionId"] == saved["questionId"]), None)
            if not question or question["status"] == "expired":
                raise ValueError("This journey's Ask card is missing or expired; start a fresh journey")
            if question["status"] != "answered":
                saved.update(status="waiting_input", ok=False,
                             next="Stop this turn. After the person answers the Ask card, call neyvia.program.journey with this runId.")
                atomic_write_json(path, saved)
                return saved
            answer = question["answer"]
            sizes = {"Desktop (1440 px)": 1440, "Phone (390 px)": 390}
            if answer not in sizes:
                raise ValueError("Answer did not select a capture size; start a fresh journey")
            saved["steps"]["answer"] = {key: question[key] for key in ("questionId", "answer", "answeredAt")}
            atomic_write_json(path, saved)
            inspected = gateway.call_native("preview.inspect", {"url": saved["url"]})
            saved["steps"]["inspect"] = inspected
            if inspected.get("ok") is False:
                raise RuntimeError("Preview inspection failed; inspect the retained envelope")
            # Narrow this existing gateway to its supported observational PNG
            # path: managed output only, same live authorizer, no new grants.
            observer = copy.copy(gateway)
            observer.allow_mutations = False
            observer.permission_mode = "read-only"
            captured = observer.call_native("preview.screenshot", {"url": saved["url"], "width": sizes[answer],
                "height": 900, "waitFor": saved["waitFor"], "waitUntil": "load"}, action_id=identity + ":capture")
            saved["steps"]["capture"] = captured
            if captured.get("ok") is False:
                raise RuntimeError("Preview capture did not complete; inspect the retained envelope")
            payload = unwrap(captured)
            _journey_png(gateway, payload)
            saved.update(status="completed", ok=True)
            saved.pop("error", None)
            saved.pop("next", None)
        except Exception as exc:
            saved.update(status="failed", ok=False, error=type(exc).__name__ + ": " + str(exc)[:2000])
            saved.pop("next", None)
            saved.setdefault("failures", []).append({"error": saved["error"],
                "captureReceiptPath": saved["steps"].get("capture", {}).get("receipt_path")})
        atomic_write_json(path, saved)
        return saved
DESCRIPTION = ("Run a short Python program to call many Neyvia tools, filter and count results in one model round. "
    "Use look(path='README.md'), find(do='text', query='total') and the other doors, or an exact tool: "
    "tool('workspace.read', {'path':'manuals/example.manual.json'}) or workspace_read(path='...'). "
    "Tool results are full gateway JSON envelopes. Only printed output returns, plus a tool-call summary. "
    "Supports loops, functions, try/raise, comprehensions, json and basic builtins; no files, network, shell, reflection or other imports. "
    "Inspect unfamiliar data shapes before aggregating; never guess JSON field names. "
    'For mutations pass action_id outside the arguments object: tool("workspace.write", {"path":"notes.txt","content":"Saved"}, action_id="save-notes-1"). '
    "Normal permissions and action_id for mutations still apply. Read the program-calling manual.")
SCHEMA = {"type": "object", "properties": {
    "code": {"type": "string", "minLength": 1, "maxLength": 32768},
    "timeoutSeconds": {"type": "integer", "minimum": 1, "maximum": 300, "default": 60},
    "memoryMb": {"type": "integer", "minimum": 64, "maximum": 1024, "default": 256},
    "maxOutputBytes": {"type": "integer", "minimum": 256, "maximum": 65536, "default": 16384},
    "maxToolCalls": {"type": "integer", "minimum": 1, "maximum": 1024, "default": 128}}, "required": ["code"]}


def tool_spec(spec_type):
    return spec_type(name=NAME, description=DESCRIPTION, category="neyvia", input_schema=SCHEMA, mutability_class="read")


def sdk_tool(gateway, function_tool):
    """One binding for both SDK transports, with the normal compact model view."""
    @function_tool(name_override="neyvia_program_run", description_override=DESCRIPTION)
    def program_run(code: str, timeoutSeconds: int = 60, memoryMb: int = 256,
                    maxOutputBytes: int = 16384, maxToolCalls: int = 128) -> str:
        from .model_view import model_view
        result = gateway.call_native(NAME, {"code": code, "timeoutSeconds": timeoutSeconds,
            "memoryMb": memoryMb, "maxOutputBytes": maxOutputBytes, "maxToolCalls": maxToolCalls})
        return json.dumps(model_view(result), ensure_ascii=False, separators=(",", ":"))
    return program_run


def _worker_python() -> str:
    """The interpreter that runs programs. A venv's launcher starts a second process, which the one-process job below
    refuses (the worker died at once with a broken pipe). The worker needs only the standard library (-I -S)."""
    from .subprocess_utils import own_interpreter
    return own_interpreter()


def _windows_job(process, memory_mb):
    """Fail closed if the OS cannot install the hard memory/child-process limits."""
    import win32api
    import win32job
    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] = (win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
        | win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS)
    info["BasicLimitInformation"]["ActiveProcessLimit"] = 1
    info["ProcessMemoryLimit"] = memory_mb * 1024 * 1024
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    handle = win32api.OpenProcess(0x0100 | 0x0001, False, process.pid)
    try:
        win32job.AssignProcessToJobObject(job, handle)
    finally:
        handle.Close()
    return job


def run(gateway, args, *, dispatcher=None):
    if os.environ.get("NEYVIA_PROGRAM_CALLING", "1") == "0":
        return {"ok": False, "status": "disabled", "message": "Program calling is disabled for this run."}
    if ACTIVE.get():
        return {"ok": False, "status": "failed", "error": "Nested program runs are unavailable"}
    token = ACTIVE.set(True)
    try:
        return _run(gateway, args, dispatcher or gateway.call_native)
    finally:
        ACTIVE.reset(token)


_CATALOG = {"tools_search": "neyvia.tools.search", "tools_describe": "neyvia.tools.describe"}
# The owner is asked and may still allow the call: the program stops so nothing races that decision.
_ASKING = frozenset({"approval_required", "waiting_input"})
# Refused outright for this call (nothing ran): raised in the program as ToolRefused, which try/except can catch.
_REFUSED = frozenset({"mutation_outside_contract", "action_id_required", "cl_goal_required", "scope_denied"})


def _refusal(name, status, value):
    """What the program and the caller see about one refused call: tool, status, why, and the next step when known."""
    value = value if isinstance(value, dict) else {}
    why = next((str(value[key]) for key in ("error", "message", "reason", "refusalReason") if value.get(key)), status)
    step = next((value[key] for key in ("nextAction", "next", "recovery") if value.get(key)), None)
    row = {"tool": name, "status": status, "message": why[:600]}
    if step is not None:
        row["nextAction"] = step if isinstance(step, str) else json.dumps(step, default=str)[:600]
    return row


def _catalog_call(root, name, arguments):
    """Read-only tool discovery for programs, the same ranking the harness packs use."""
    from .claude_code_host import catalog_tools
    rows = catalog_tools(Path(root))
    arguments = arguments if isinstance(arguments, dict) else {}
    if name.endswith("search"):
        from .tool_intent import rank
        limit = max(1, min(int(arguments.get("limit") or 8), 20))
        found = rank([{"name": r["neyviaName"], "description": r["description"]} for r in rows],
                     str(arguments.get("query") or ""), limit)
        return {"ok": True, "status": "completed", "tools": found}
    found = next((row for row in rows if row["neyviaName"] == arguments.get("name")), None)
    return {"ok": bool(found), "status": "completed" if found else "failed", "tool": found or {},
            "error": None if found else "Use an exact name from tools_search"}


def _out_of_time(result, answers, timeout, room=12_000):
    """What a program that ran out of time still hands back: the finished calls with their answers (newest kept whole
    first, within `room` characters), and the calls still running, which nothing may assume failed."""
    finished = []
    for name, value in reversed(answers):
        if isinstance(value, dict) and "receipt_path" in value and "result" in value:
            value = value["result"]
        text = json.dumps(value, ensure_ascii=False, default=str)
        if len(text) > room:
            finished.append({"tool": name, "result": text[:max(0, min(room, 400))], "cut": len(text)})
            room = max(0, room - 400)
            continue
        room -= len(text)
        finished.append({"tool": name, "result": value})
    running = [{"tool": row["tool"], **({"actionId": row["actionId"]} if row.get("actionId") else {})}
               for row in result["tools"] if row["status"] in {"running", "action_uncertain"}]
    then = ("Still running when the time ended: " + ", ".join(row["tool"] for row in running) + ". It may finish on its own: read its "
            "state before calling it again. " if running else "")
    return {"status": "timed_out", "finished": finished[::-1], "stillRunning": running,
            "next": then + "Use the finished answers below, then run the rest in a smaller program"
                    + (f" or pass timeoutSeconds (now {timeout}, at most 300)." if timeout < 300 else ".")}


def _run(gateway, args, dispatcher):
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from .durability import atomic_write_json
    from .program_worker import validate, MAX_FRAME
    from .tool_doors import tool_names
    code = args["code"]
    started = time.monotonic()
    result = {"schema": "neyvia.program-run.v1", "runId": "program-" + uuid.uuid4().hex,
              "ok": False, "status": "failed", "stdout": "", "tools": [], "truncated": False}
    process = None
    job = None
    answers = []  # what each finished call returned, kept for a program that runs out of time before printing it
    try:
        validate(code)
        timeout = max(1, min(int(args.get("timeoutSeconds", 60)), 300))
        memory = max(64, min(int(args.get("memoryMb", 256)), 1024))
        output_limit = max(256, min(int(args.get("maxOutputBytes", 16384)), 65536))
        call_limit = max(1, min(int(args.get("maxToolCalls", 128)), 1024))
        result["limits"] = {"timeoutSeconds": timeout, "memoryMb": memory,
                            "maxOutputBytes": output_limit, "maxToolCalls": call_limit}
        # No inherited credentials, user site, PYTHONPATH, or interactive windows.
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP") if key in os.environ}
        process = subprocess.Popen([_worker_python(), "-I", "-S", "-B", str(Path(__file__).with_name("program_worker.py"))],
            cwd=gateway.root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", **hidden_windows_subprocess_kwargs())
        if os.name == "nt":
            job = _windows_job(process, memory)
        aliases = {}
        for name in gateway.native._specs:
            alias = re.sub(r"[^a-zA-Z0-9_]", "_", name)
            if alias not in aliases:
                aliases[alias] = name
        # Discovery is not a registered action, so a program calling tools_search failed with "Unknown exact CL
        # action" (7 Dec, Heist chat). Offer the catalog read here, answered below without the dispatcher.
        for alias, name in _CATALOG.items():
            aliases.setdefault(alias, name)
        for name in tool_names():  # look(path=...) reads the same in a program as outside one
            aliases.setdefault(name.removeprefix("neyvia."), name)
        process.stdin.write(json.dumps({"code": code, "tools": aliases, "memoryMb": memory,
                                      "maxOutputBytes": output_limit}) + "\n")
        process.stdin.flush()
        events = queue.Queue(maxsize=8)
        reader_stopped = threading.Event()
        def offer(event):
            while not reader_stopped.is_set():
                try:
                    events.put(event, timeout=0.1)
                    return
                except queue.Full:
                    pass
        def reader():
            try:
                while not reader_stopped.is_set():
                    line = process.stdout.readline(MAX_FRAME + 1)
                    if not line:
                        offer({"kind": "eof"})
                        return
                    offer(json.loads(line))
            except Exception:
                offer({"kind": "eof"})
        threading.Thread(target=reader, daemon=True).start()
        deadline = started + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Program exceeded its {timeout}-second time limit")
            try:
                event = events.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(f"Program exceeded its {timeout}-second time limit") from None
            kind = event.get("kind")
            if kind == "stdout":
                raw = (result["stdout"] + event["text"]).encode("utf-8")
                result["stdout"] = raw[:output_limit].decode("utf-8", errors="ignore")
                result["truncated"] |= event["truncated"] or len(raw) > output_limit
            elif kind == "call":
                name = event["tool"]
                if not isinstance(name, str) or len(name) > 160:
                    raise ValueError("Use one exact registered tool name (at most 160 characters)")
                if name == NAME:
                    raise ValueError("Nested program runs are unavailable")
                if len(result["tools"]) >= call_limit:
                    raise ValueError(f"Program reached its {call_limit}-tool limit; increase maxToolCalls for larger batches")
                call_started = time.monotonic()
                row = {"tool": name, "status": "running", "actionId": event.get("actionId", "")}
                result["tools"].append(row)
                try:
                    answer = queue.Queue(maxsize=1)
                    def dispatch(name=name, event=event, answer=answer):
                        try:
                            if _CATALOG.get(name, name) in _CATALOG.values():
                                answer.put((True, _catalog_call(gateway.root, _CATALOG.get(name, name), event["arguments"])))
                                return
                            answer.put((True, dispatcher(name, event["arguments"], action_id=event.get("actionId", ""))))
                        except Exception as exc:
                            answer.put((False, exc))
                    context = copy_context()
                    threading.Thread(target=context.run, args=(dispatch,), daemon=True).start()
                    try:
                        success, value = answer.get(timeout=max(0, deadline - time.monotonic()))
                    except queue.Empty:
                        row["status"] = "action_uncertain"
                        raise TimeoutError(f"Program exceeded its {timeout}-second time limit while {name} was still running") from None
                    if not success:
                        raise value
                    row.update(status=value.get("status", "completed" if value.get("ok", True) else "failed"),
                               receiptPath=value.get("receiptPath") or value.get("receipt_path") or value.get("operationReceiptPath"))
                    gated = row["status"] in _ASKING
                    reply = {"gate": gated, "value": value}
                    answers.append((name, value))
                    if gated:
                        result["gate"] = value
                    elif row["status"] in _REFUSED:
                        # A refusal is final for this one call and nothing ran, so the program may catch it and go on:
                        # every later call meets its own gates. 8 Dec: one cl_goal_required read inside a try/except
                        # loop over tools ended the whole program, and the reads before it came back only in the error.
                        refusal = _refusal(name, row["status"], value)
                        result.setdefault("refused", []).append(refusal)
                        reply = {"refused": refusal}
                except TimeoutError:
                    raise
                except Exception as exc:
                    row["status"] = "failed"
                    reply = {"error": type(exc).__name__ + ": " + str(exc)[:2000]}
                row["durationMs"] = round((time.monotonic() - call_started) * 1000)
                if reply.get("gate"):
                    # The owner is being asked (approval, an answer): stop in the parent, so even a bare except in
                    # model code cannot swallow the question and continue with later side effects meanwhile.
                    result.update(status=row["status"], ok=False)
                    if value.get("error"):
                        result["error"] = value["error"]
                    break
                encoded = json.dumps(reply)
                if len(encoded) > MAX_FRAME - 1:
                    encoded = json.dumps({"error": "Tool result exceeds program transport limit; request a smaller page"})
                process.stdin.write(encoded + "\n")
                process.stdin.flush()
            elif kind == "done":
                result.update(status=event["status"], ok=event["status"] == "completed")
                if event.get("error"):
                    result["error"] = event["error"]
                if result.get("refused"):
                    caught = event["status"] == "completed"
                    result["refusedNote"] = (f"{len(result['refused'])} call(s) were refused and {'caught by the program' if caught else 'not caught'}; "
                                             "nothing ran for them. Each refusal names its tool, status and next step.")
                break
            else:
                raise RuntimeError("Program worker stopped (possibly its memory limit)")
    except Exception as exc:
        result["error"] = type(exc).__name__ + ": " + str(exc)[:2000]
        if isinstance(exc, TimeoutError):
            result.update(_out_of_time(result, answers, timeout))
    finally:
        if "reader_stopped" in locals():
            reader_stopped.set()
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()
        if job is not None:
            job.Close()
    result["durationMs"] = round((time.monotonic() - started) * 1000)
    # Persist code and summary for inspection, never intermediate tool payloads.
    path = gateway.work_root / ".agent_control" / "programs" / (result["runId"] + ".json")
    atomic_write_json(path, {**{key: value for key, value in result.items() if key != "finished"}, "code": code})
    result["receiptPath"] = str(path)
    return result


def read_receipt(root, run_id):
    """Owner UI read: opaque IDs only, and never a caller-supplied path."""
    if not re.fullmatch(r"(?:program|anthropic)-[a-f0-9]{32}", run_id):
        raise ValueError("Invalid program receipt ID")
    directory = Path(root).resolve() / ".agent_control" / "programs"
    if not directory.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("Program receipts must stay inside the workspace")
    path = directory / (run_id + ".json")
    if not path.is_file() or path.is_symlink() or path.resolve().parent != directory.resolve():
        raise ValueError("The saved program is unavailable")
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("The saved program exceeds the UI receipt size limit")
    value = json.loads(path.read_text(encoding="utf-8"))
    # Identity in old Anthropic receipts is supplied by their managed filename.
    if value.get("runId", run_id) != run_id:
        raise ValueError("Program receipt identity mismatch")
    return value
