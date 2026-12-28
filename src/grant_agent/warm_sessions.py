"""Bounded, project-local native interpreters; no shared permissions or task state.

Workers run the existing CLI for each request with that request's complete env.
Only imports and provider connections stay warm. A failed/uncertain invocation is
never replayed. Idle and evicted workers are stopped with their owned children.
"""
from __future__ import annotations

import atexit
import contextlib
import contextvars
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .subprocess_utils import hidden_windows_subprocess_kwargs, own_python_path, stop_owned_process
from .tool_discovery import agent_env

_TRACEBACK_TAIL = re.compile(r"^(?:[A-Za-z_][\w]*\.)*[A-Z]\w*(?:Error|Exception|Exit|Interrupt|Violation): (.+)$")


def failure_line(stderr: str) -> str:
    """The reason a worker's turn failed, as the chat shows it: its traceback's last line without the Python class name
    ("ValueError: Goal mode needs ..." read as an internal label, 2 Nov)."""
    last = (stderr.strip().splitlines() or ["Native invocation failed."])[-1].strip()
    matched = _TRACEBACK_TAIL.match(last)
    return matched.group(1).strip() if matched and matched.group(1).strip() else last


def limits():
    # Two retained projects fit alongside ASR. Operators can disable retention or
    # tune the idle window without imposing a deadline on an active model turn.
    count = int(os.environ.get("NEYVIA_WARM_PROJECTS", "2"))
    idle = float(os.environ.get("NEYVIA_WARM_IDLE_SECONDS", "300"))
    if not 0 <= count <= 4 or not 1 <= idle <= 3600:
        raise ValueError("Warm projects must be 0..4 and idle seconds 1..3600.")
    return count, idle


def _low_memory(room_gb=0.0, *, require_reading=False):
    # Optional warm imports must yield to foreground work/ASR under pressure.
    # Active turns are never cancelled. Retention can also be disabled with
    # NEYVIA_WARM_PROJECTS=0; no model/provider route is changed.
    try:
        import psutil
        from .chat_work_policy import MIN_FREE_MEMORY_GB
        # Optional idle imports must yield before the same free-memory gate
        # holds foreground workers. Busy turns remain excluded by the reaper.
        return psutil.virtual_memory().available < (MIN_FREE_MEMORY_GB + room_gb) * 1024 ** 3
    except ImportError:
        return require_reading


# The spare interpreter. One that memory pressure ended used to be started again as soon as free memory was back over
# the same line, which its own import then crossed: with about 3 GB free the idle service started and killed an
# interpreter every few seconds (15 Dec). It now needs room beyond the line, and rests longer after each such end.
SPARE_ROOM_GB = 1.0
SPARE_REST_SECONDS = 60.0
SPARE_REST_MAX_SECONDS = 900.0
# Nobody opened, typed in or sent to a chat for this long: the spare goes too, and the next sign of a person starts it.
SPARE_KEEP_SECONDS = 1800.0
REAP_SECONDS = 5.0  # how often idle workers are weighed against free memory


def startup_phase(payload, name, started):
    if name == "native.enter":
        payload["_nativeStartup"] = {}
    phases = payload.setdefault("_nativeStartup", {})
    phases[name] = round((time.perf_counter() - started) * 1000)
    callback = payload.get("_onRuntimeEvent")
    if callable(callback) and name == "native.dispatch":
        callback({"kind": "runtime.progress", "message": "", "data": {
            "eventType": "startup.phase", "phase": name, "elapsedMs": phases[name], "phaseTimingsMs": dict(phases)}})


def chat_startup_phases(root, turn_id):
    started = time.perf_counter()
    phases = {}
    def mark(name):
        phases[name] = round((time.perf_counter() - started) * 1000)
        # One bounded diagnostic frame, not a durable file/contract write per
        # tiny step on the latency-sensitive path.
        if turn_id and name == "chat.attachments":
            from .chat_stream import append_chat_stream
            append_chat_stream(root, turn_id, {"kind": "runtime.progress", "message": "", "data": {
                "eventType": "startup.phase", "phase": name, "elapsedMs": phases[name], "phaseTimingsMs": dict(phases)}})
    return mark


_prepared_memory = contextvars.ContextVar("native_prepared_memory", default=None)
_prepared_agent_run = contextvars.ContextVar("native_prepared_agent_run", default=None)
_recovery_launch_tools = contextvars.ContextVar("native_recovery_launch_tools", default=None)


def validate_recovery_authority(authority, *, permission_mode, workspace_root, tool_scope=None):
    """Validate only an already persisted host launch snapshot, never synthesize one."""
    from .native_access import FULL_ACCESS_DENIED, MAX_GRANT_NAMES
    ranks = {"read-only": 0, "workspace": 1, "full-access": 2}
    if not isinstance(authority, dict) or set(authority) != {"source", "permissionMode", "allowMutations", "mutationTools", "executionRoot"}:
        raise ValueError("Original Native launch authority is missing or malformed")
    mode, names, root = authority["permissionMode"], authority["mutationTools"], authority["executionRoot"]
    if (authority["source"] != "native-launch-v1" or mode not in ranks or permission_mode not in ranks
            or ranks[mode] > ranks[permission_mode] or type(authority["allowMutations"]) is not bool
            or authority["allowMutations"] != (mode != "read-only")
            or not isinstance(names, list) or len(names) > MAX_GRANT_NAMES
            or any(not isinstance(n, str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,119}", n) for n in names)
            or names != sorted(set(names)) or set(names) & FULL_ACCESS_DENIED
            or mode == "read-only" and names
            or (tool_scope or {}).get("name") == "read-only" and mode != "read-only"
            or not isinstance(root, str) or not root or not Path(root).is_absolute()
            or not workspace_root):
        raise ValueError("Original Native launch authority does not match the admitted run")
    if mode != "read-only" and Path(root).resolve() != Path(workspace_root).resolve():
        raise ValueError("Original Native execution root does not match the admitted run")
    return {**authority, "mutationTools": list(names)}


def context_adapter_matches(run):
    """Only the concrete store-backed adapter may prepare its own source run."""
    from .connected_sessions.neyvia import NeyviaAdapter
    return isinstance(run.adapter, NeyviaAdapter) and run.data.get("app") == run.adapter.app


@contextlib.contextmanager
def bind_run_memory(root, backend, run_id, message, *, session_id):
    """Only an admitted live broker run can supply this private handoff."""
    from .connected_sessions.broker import broker_for
    from .memory_recall import TRUST, END
    broker = broker_for(root, backend)
    with broker._lock:
        run = broker._live.get(run_id)
        if (run is None or run.terminal or run.stop_requested or getattr(run, "memory_revoked", False)
                or run.data.get("sessionId") != session_id
                or not context_adapter_matches(run)
                or not run.data.get("workspaceRoot")):
            raise ValueError("Connected agent launch is not an active scoped run")
        project = str(Path(run.data["workspaceRoot"]).resolve())
        context = getattr(run, "memory_context", None)
        packet = getattr(run, "memory_packet", None)
        mark = bool(getattr(run, "memory_generation", None) is not None)
    binding = None
    if context is not None and packet and packet.get("section") and message.startswith(TRUST) and END in message:
        # The broker may have added its scoped briefing inside the same block.
        section = message[:message.index(END) + len(END)]
        binding = (context, {"identity": list(context.identity), "generation": packet["generation"],
                    "section": section, "mark": mark, "given": packet.get("given")})
    token = _prepared_memory.set(binding)
    run_token = _prepared_agent_run.set((broker, run_id, session_id, project))
    try:
        yield
    finally:
        _prepared_agent_run.reset(run_token)
        _prepared_memory.reset(token)


def _same_grant(before, now, ended):
    """Whether a turn that is tried again (the model was busy) gets exactly the authority of its first try. A read-only
    program works in a copy of the project that is made for one try and then deleted, so the next try names a new copy
    of the same project; once the earlier try has ended, that is no other grant. Everything else has to be equal."""
    from .read_only_workspace import is_read_only_copy
    if before == now:
        return True
    if (not ended or not isinstance(before, dict) or set(before) != set(now)
            or any(before[key] != now[key] for key in now if key != "executionRoot")
            or now["permissionMode"] != "read-only" or now["allowMutations"] or now["mutationTools"]):
        return False
    old, new = Path(str(before["executionRoot"])), Path(now["executionRoot"])
    return is_read_only_copy(old) and is_read_only_copy(new) and old.parent.parent == new.parent.parent


@contextlib.contextmanager
def launch_agent_binding(root, project, path, *, permission_mode, native_mutation_tools, role):
    """Create a one-turn channel only from the adapter's admitted live run."""
    binding = _prepared_agent_run.get()
    if binding is None:
        yield {}
        return
    broker, run_id, session_id, bound_project = binding
    if Path(project).resolve() != Path(bound_project) and permission_mode != "read-only":
        raise ValueError("Connected agent launch project changed")
    from .agent_call_binding import issue, revoke
    from .native_access import FULL_ACCESS_DENIED, mutation_tools_for_mode
    # Match the CLI's actual config validation, including role downgrades and
    # intersection with the selected mode. These values come from host launch
    # arguments, never from a request header, prompt or child's environment.
    mode = "read-only" if role in {"reader", "planner", "verifier"} else permission_mode
    mode_tools = set(mutation_tools_for_mode(mode))
    with broker._lock:
        run = broker._live.get(run_id)
        recovering = bool(run and (run.data.get("recoveryParentRunId") or run.data.get("continuationParentRunId")))
        saved_authority = run.data.get("nativeAuthority") if recovering else None
    if recovering:
        authority = validate_recovery_authority(saved_authority, permission_mode=permission_mode,
                                                workspace_root=bound_project, tool_scope=run.data.get("toolScope"))
        tools = authority["mutationTools"]
        if mode != authority["permissionMode"] or Path(project).resolve() != Path(authority["executionRoot"]).resolve():
            raise ValueError("Recovery launch mode or execution root changed")
        if native_mutation_tools is not None:
            selected = set(native_mutation_tools)
            selected = selected - FULL_ACCESS_DENIED if mode == "full-access" else selected & mode_tools
            if selected != set(tools):
                raise ValueError("Recovery launch tool selection does not match original authority")
        if mode != "full-access" and not set(tools).issubset(mode_tools):
            raise ValueError("Original Native tools are no longer supported by this mode")
        if mode == "full-access":
            # MCP also intersects the explicit selection with the execution
            # registry. Do not silently drop an original name on recovery.
            from .native_tools import NativeToolRegistry
            if not set(tools).issubset(set(NativeToolRegistry(Path(project))._specs) - FULL_ACCESS_DENIED):
                raise ValueError("Original Native tools are no longer supported by the execution registry")
    elif mode == "full-access":
        # Full dynamically admits registered tools, not merely the explicit
        # baseline. Freeze the same execution and host registries used by the
        # bound gateway; later registrations must not widen this run.
        from .native_tools import NativeToolRegistry
        names = set(NativeToolRegistry(Path(project))._specs)
        names.update(name for name in NativeToolRegistry(Path(root))._specs if name.startswith("neyvia."))
        tools = (names if native_mutation_tools is None else names.intersection(native_mutation_tools)) - FULL_ACCESS_DENIED
    else:
        tools = mode_tools if native_mutation_tools is None else mode_tools.intersection(native_mutation_tools)
    if not recovering:
        tools = sorted(tools)
        authority = {"source": "native-launch-v1", "permissionMode": mode,
                     "allowMutations": mode != "read-only", "mutationTools": tools,
                     "executionRoot": str(Path(project).resolve())}
    with broker._lock:
        live = broker._live.get(run_id)
        if (live is None or live.terminal or live.stop_requested or getattr(live, "memory_revoked", False)
                or live.data.get("sessionId") != session_id
                or Path(live.data.get("workspaceRoot") or "").resolve() != Path(bound_project)):
            raise ValueError("Connected agent launch is no longer live")
        ranks = {"read-only": 0, "workspace": 1, "full-access": 2}
        requested = live.data.get("permissionMode")
        if (requested in ranks and ranks[mode] > ranks[requested]
                or (live.data.get("toolScope") or {}).get("name") == "read-only" and mode != "read-only"):
            raise ValueError("Connected launch exceeds its admitted permission scope")
        if live.data.get("nativeAuthority") is not None and not _same_grant(
                live.data["nativeAuthority"], authority, not recovering and getattr(live, "launch_ended", False)):
            raise ValueError("Connected agent launch authority changed within the turn")
        live.data["nativeAuthority"] = authority
        broker._persist(live)
        # Both identities come from this prepared broker context and the active
        # Native controller. Persist them before exposing a usable credential.
        association = bind_active_native_execution(root)
        if association is None:
            live.data['nativeExecutionTracking'] = {'available': False, 'reason': 'native_controller_context_missing'}
            broker._persist(live)
        secret = issue(root, run_id=run_id, session_id=session_id, project=bound_project)
        if live.stop_requested:  # stopped while it was made: whoever stopped it may have looked before it was there
            revoke(root, secret)
            raise ValueError("Connected agent launch is no longer live")
        live.launch_ended = False
    created = False
    recovery_token = _recovery_launch_tools.set((tuple(tools), path.parent, bound_project) if recovering else None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(secret)
        if live.data.get("continuationParentRunId"):
            from .chat_work_recovery import initialize_successor_gateway
            initialize_successor_gateway(broker, secret)
        yield {"NEYVIA_AGENT_BINDING_FILE": str(path), "NEYVIA_AGENT_BINDING_REQUIRED": "1"}
    finally:
        _recovery_launch_tools.reset(recovery_token)
        # An exclusive-create failure must not remove another invocation's
        # channel. Nor may cleanup delete a file whose contents were replaced.
        if created:
            try:
                if path.read_text(encoding="ascii") == secret:
                    path.unlink()
            except (OSError, UnicodeError):
                pass
        revoke(root, secret)
        live.launch_ended = True  # its credential is gone: a next try of this turn may get the same grant


def _ended_try(live, association, root):
    """Whether the run's association names an earlier try of this same turn that is over: the model was busy, its
    credential is revoked and its Native controller has finished."""
    from .chat_run_control import _TERMINAL_STATES, _read_json, _run_path
    before = live.data.get('nativeExecutionBinding')
    if not getattr(live, 'launch_ended', False) or not isinstance(before, dict) or set(before) != set(association):
        return False
    if any(before[key] != association[key] for key in ('schema', 'runId', 'sessionId', 'stateRoot', 'projectRoot')):
        return False
    return (_read_json(_run_path(root, before['nativeTurnId'])) or {}).get('state') in _TERMINAL_STATES


def bind_active_native_execution(root):
    """Bind the prepared, live broker run to its actual Native controller.

    This private launch seam accepts no run ID, owner flag or model-supplied
    expected map. Missing controller context leaves ordinary legacy execution
    available, explicitly without an automatic-recovery association.
    """
    import hashlib
    from .chat_run_control import _current_run, _read_json, _run_path, _write_state, process_started_at
    prepared = _prepared_agent_run.get()
    native = _current_run.get()
    if prepared is None or native is None:
        return None
    broker, run_id, session_id, project = prepared
    root = Path(root).resolve()
    if Path(broker.root).resolve() != root or native.path.resolve() != _run_path(root, native.path.stem).resolve():
        raise ValueError('Prepared broker and Native controller roots differ')
    with broker._lock:
        live = broker._live.get(run_id)
        if (live is None or live.terminal or live.stop_requested or getattr(live, 'memory_revoked', False)
                or not context_adapter_matches(live) or live.data.get('sessionId') != session_id
                or Path(live.data.get('workspaceRoot') or '').resolve() != Path(project).resolve()):
            raise ValueError('Prepared broker execution is no longer live')
        if live.data.get('app') != 'neyvia':
            return None  # A CLI source gets its bound tool channel, not Native recovery authority.
        state = _read_json(native.path)
        if (not isinstance(state, dict) or state.get('token') != native.token or state.get('state') != 'running'
                or state.get('processId') != os.getpid()
                or state.get('processStartedAt') != process_started_at(os.getpid())):
            raise ValueError('Native controller registration changed')
        expected = state.get('codexInventoryExpected')
        if expected is not None and (not isinstance(expected, dict) or expected.get('sessionId') != session_id.rsplit(':', 1)[-1]):
            raise ValueError('Native provider session differs from the prepared broker session')
        association = {'schema': 'neyvia.native-broker-binding.v1', 'runId': run_id, 'sessionId': session_id,
            'nativeTurnId': native.path.stem, 'nativeTokenDigest': hashlib.sha256(native.token.encode('ascii')).hexdigest(),
            'nativeStartedAt': state['startedAt'], 'nativeOwnerPid': state['processId'],
            'nativeOwnerStartedAt': state['processStartedAt'], 'stateRoot': str(root), 'projectRoot': str(Path(project).resolve())}
        if (state.get('brokerRunBinding') not in (None, association)
                or live.data.get('nativeExecutionBinding') not in (None, association) and not _ended_try(live, association, root)):
            raise ValueError('An execution cannot be rebound to another Native or broker run')
        # A crash between these independent durable writes never establishes a
        # valid association: readers require both exact copies and token digest.
        _write_state(native.path, {**state, 'brokerRunBinding': association})
        live.data['nativeExecutionBinding'] = association
        live.data['nativeExecutionTracking'] = {'available': True, 'source': 'prepared-broker-and-active-native'}
        broker._persist(live)
        return association


def launch_memory(root, project, path, fallback):
    from .neyvia_memory_tools import launcher_scope
    from .durability import atomic_write_json
    binding = _prepared_memory.get()
    if binding and (Path(binding[0].root).resolve() != Path(root).resolve()
                    or Path(binding[0].project_path).resolve() != Path(project).resolve()):
        binding = None
    context = binding[0] if binding else fallback()
    env = {"NEYVIA_MEMORY_SCOPE": launcher_scope(context), "NEYVIA_MEMORY_HOST_ROOT": str(Path(root).resolve()),
           "NEYVIA_NATIVE_MEMORY_PREPARED_FILE": ""}
    if binding:
        atomic_write_json(path, binding[1])
        env["NEYVIA_NATIVE_MEMORY_PREPARED_FILE"] = str(path)
    return env


def read_prepared_memory(path, context, prompt, continuation):
    """Verify scope and actual prompt content; revocation is checked by caller."""
    if not path:
        return None
    file = Path(path).resolve()
    if not any(file.is_relative_to(Path(root).resolve()) for root in (context.root, context.project_path)):
        raise ValueError("Prepared memory file is outside its bound workspace.")
    if file.stat().st_size > 64 * 1024:
        raise ValueError("Prepared memory packet exceeds the context bound.")
    packet = json.loads(file.read_text(encoding="utf-8"))
    if (packet.get("identity") != list(context.identity) or type(packet.get("generation")) is not int
            or packet["generation"] < 0 or type(packet.get("mark")) is not bool
            or packet.get("given") is not None and not isinstance(packet["given"], list)):
        raise ValueError("Prepared memory binding is invalid.")
    section = packet.get("section")
    if not isinstance(section, str) or not section or section not in prompt or (continuation is not None and section not in continuation):
        raise ValueError("The bound memory packet is missing from the model prompt.")
    return packet


class Worker:
    def __init__(self, cwd, env, *, spare=False, pending=False):
        self.cwd = str(Path(cwd).resolve())
        env = _preparation_env(env.get("NEYVIA_UI_STATE_ROOT") or cwd, env)
        # Only the bootstrap sees this scheduling hint, never a turn binding.
        env["NEYVIA_WORKER_TURN_PENDING"] = "1" if pending else "0"
        self.spare = spare
        self.mirror_turn = False
        self.sdk_imports = spare and _sdk_imports_enabled(env)
        if not self.sdk_imports:
            env.pop("NEYVIA_MAC_SDK_IMPORTS", None)
        self.adopted = False
        self.ready = threading.Event()
        self.preparation = {}
        self.busy = False
        self.retiring = False
        self._stop_lock = threading.Lock()
        self.used = time.monotonic()
        self.messages = queue.Queue()
        # The service puts its source on sys.path, not in PYTHONPATH: a worker started from os.environ alone (prewarm)
        # could not import itself, exited at once, and the next turn wrote into a closed pipe ("Broken pipe").
        from .local_network_policy import LOCAL_WORKER, worker_policy
        env = {**env, "PYTHONPATH": own_python_path(env.get("PYTHONPATH") or ""), **worker_policy()}
        # -P: Python looks for modules in the folder it starts in first, and that is the project. A json.py or a
        # grant_agent folder in a downloaded project would run here before the chat had said a word.
        self.process = subprocess.Popen(list(LOCAL_WORKER),
            cwd=self.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
            **hidden_windows_subprocess_kwargs(new_process_group=True))
        from .local_network_policy import register_idle_child
        register_idle_child(self.process, kind="Chat worker", busy=lambda: self.busy, stop=self._stop_for_local_only)
        for name in ("stdout", "stderr"):
            threading.Thread(target=self._read, args=(name,), daemon=True).start()

    def _stop_for_local_only(self):
        # Runs under the policy lock. A thread that holds one of this pool's locks can be waiting for that lock to
        # start a program, so none of them is taken here; the reaper takes the worker off the list.
        from .local_network_policy import stop_child
        self.retiring = True
        if self.busy:  # a chat took it just now
            self.retiring = False
            return False
        return stop_child(self.process)

    def _read(self, name):
        for line in getattr(self.process, name):
            if name == "stdout":
                try:
                    row = json.loads(line)
                except ValueError:
                    row = {}
                if row.get("type") == "ready":
                    self.preparation = row.get("preparation", {})
                    self.ready.set()
                    _record()
                    if self.sdk_imports and self.spare and "sdkImportMs" in self.preparation:
                        # Reconsider the next free slot only after this interpreter finished importing.
                        _schedule_spare()
                    continue
            self.messages.put((name, line))
        self.messages.put((name, None))

    def stop(self):
        # An exited parent may still have owned descendants. Never substitute
        # parent.poll() for the lifetime-checked tree helper's actual result.
        self.retiring = True
        with self._stop_lock:
            return stop_owned_process(self.process)

    def run(self, args, env, timeout, on_event):
        from .chat_run_control import ChatRunCancelled, chat_cancellation_requested, note_runtime_process
        from .web_backend import _parse_process_payload, _utc_now
        started, at = time.monotonic(), _utc_now()
        note_runtime_process(self.process.pid)
        output, errors, fragment = [], [], ""
        # Text deltas are merged for up to 100 ms, as on the cold path (runtime_capture): one locked stream append per
        # word made a long reply thousands of file writes (12 Nov). The first delta still goes out at once.
        from .chat_stream import StreamCoalescer
        relay = StreamCoalescer(on_event) if on_event else None
        try:
            if chat_cancellation_requested():
                raise ChatRunCancelled()  # stopped before this program got the message
            try:
                self.process.stdin.write(json.dumps({"args": args[3:], "env": env, "cwd": self.cwd}) + "\n")
                self.process.stdin.flush()
            except OSError as exc:  # the worker already exited: say why, not "Broken pipe"
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                said = []
                while not self.messages.empty():
                    source, line = self.messages.get_nowait()
                    if source == "stderr" and line:
                        said.append(line)
                raise RuntimeError("The native worker exited before it took the turn"
                                   + (f": {failure_line(''.join(said))}" if said else ".")) from exc
            while True:
                if chat_cancellation_requested():
                    raise ChatRunCancelled()
                if timeout is not None and time.monotonic() - started >= timeout:
                    raise TimeoutError(f"Native runtime timed out after {timeout} seconds.")
                if relay is not None:
                    relay.flush_due()
                try:
                    source, line = self.messages.get(timeout=relay.due() if relay is not None and relay.due() is not None else .1)
                except queue.Empty:
                    if relay is not None:
                        relay.flush_due()
                    if self.process.poll() is not None:
                        raise RuntimeError("The native worker exited before completing its reply.")
                    continue
                if source == "stderr":
                    if line:
                        errors.append(line)
                    continue
                if line is None:
                    raise RuntimeError("The native worker closed before completing its reply.")
                row = json.loads(line)
                if row.get("type") == "done":
                    while _closing:
                        # Neyvia is ending and close() kills the turn's programs, so the agent may report an end that is
                        # only that: not the turn's result (see the except below). The next start continues it.
                        time.sleep(0.5)
                    if relay is not None:
                        relay.flush()
                    stdout, stderr = "".join(output), "".join(errors)
                    if row["code"]:
                        raise RuntimeError(failure_line(stderr))
                    result = _parse_process_payload(stdout, stderr)
                    return result, stdout, stderr, int((time.monotonic() - started) * 1000)
                if row.get("type") == "stdout":
                    text = row["text"]
                    output.append(text)
                    fragment += text
                    while "\n" in fragment:
                        complete, fragment = fragment.split("\n", 1)
                        if relay is not None and complete.startswith("FLUXIO_EVENT:"):
                            relay.push(json.loads(complete[len("FLUXIO_EVENT:"):]))
                elif row.get("type") == "stderr":
                    errors.append(row["text"])
        except BaseException as exc:
            if relay is not None:
                try:  # text already streamed is part of the reply that is kept after a stop or failure
                    relay.flush()
                except Exception:
                    pass
            while _closing and not isinstance(exc, (ChatRunCancelled, TimeoutError)):
                # Neyvia itself is ending and close() ended this worker. Not the turn's result: it stays recorded as
                # running, so the next start finds it cut off and continues it. This thread ends with the program.
                time.sleep(0.5)
            stopped = self.stop()  # never reuse an uncertain in-flight worker
            exc.elapsed_ms = int((time.monotonic() - started) * 1000)
            exc.process_id = self.process.pid
            exc.started_at, exc.ended_at = at, _utc_now()
            exc.process_tree_stopped = stopped
            exc.process_tree_verified = stopped
            exc.process_reaped = self.process.poll() is not None
            exc.recovery = {**getattr(exc, "recovery", {}), "code": "user_cancelled" if isinstance(exc, ChatRunCancelled) else "runtime_timeout" if isinstance(exc, TimeoutError) else "runtime_failed",
                "sideEffects": "uncertain", "retrySafety": "reconcile_before_retry"}
            raise


_lock = threading.RLock()
_workers = []
_reaper_started = False
_primed = {}
_is_worker = False
_codex_idle = []  # retained Codex connections between turns, oldest first, one per chat (warm_chats() at most)
_context_stamp = None
_spare_settings = None
_spare_thread = None
_spare_rest = 0.0      # seconds the next start waits after memory pressure ended a spare; doubles each time
_spare_after = 0.0     # monotonic time before which no spare is started
_sdk_until = 0.0       # local model used recently; idle workers may import the SDK
_pair_until = 0.0      # observed simultaneous read-only local requests
_spare_until = 0.0     # monotonic time up to which a spare is worth keeping
_closing = False
_turns_own = set()     # programs of turns that run outside the workers (web_backend._run_process_capture)

# These are task bindings, not permission grants. The latter stay in immutable
# MCP CLI flags and in the connection key. Credentials never enter this file.
CONTEXT_KEYS = frozenset({"NEYVIA_PROOF_ROOT", "NEYVIA_PROOF_CONVERSATION_ID", "NEYVIA_UI_STATE_ROOT",
    "NEYVIA_UI_BACKEND_URL", "NEYVIA_CL_TASK_ID", "NEYVIA_TASK_TEXT", "NEYVIA_TASK_TEXT_FILE",
    "NEYVIA_CL_GOAL_ROOT", "NEYVIA_MEMORY_SCOPE", "NEYVIA_MEMORY_HOST_ROOT", "NEYVIA_TASK_MEMORY_ROOT",
    "NEYVIA_AGENT_BINDING_FILE", "NEYVIA_AGENT_BINDING_REQUIRED", "NEYVIA_CHANGE_RECORD"})

_TURN_ENV_KEYS = CONTEXT_KEYS | {"NEYVIA_NATIVE_MEMORY_PREPARED_FILE", "NEYVIA_NATIVE_TURN_ID",
    "NEYVIA_NATIVE_STATE_ROOT", "NEYVIA_STEER_INBOX", "NEYVIA_STEER_ACK", "NEYVIA_QUESTION_ROOT",
    "NEYVIA_PLAN_APPROVAL_AVAILABLE", "FLUXIO_SESSION_FILE"}


def _preparation_env(root, env):
    selected = {key: value for key, value in env.items() if key not in _TURN_ENV_KEYS}
    # Only the service's storage location survives at idle. The complete current
    # environment, including all task/authority bindings, arrives with each job.
    selected["NEYVIA_UI_STATE_ROOT"] = str(Path(root).resolve())
    selected["NEYVIA_STREAM_EVENTS"] = "0"
    return selected


def snapshot():
    """Observed process/memory receipt, without env values, prompts or secrets."""
    count, idle = limits()
    rows = []
    with _lock:
        for worker in _workers:
            row = {"pid": worker.process.pid, "project": worker.cwd, "busy": worker.busy, "retiring": worker.retiring,
                "idleSeconds": round(time.monotonic() - worker.used, 3), "alive": worker.process.poll() is None}
            row.update(spare=getattr(worker, "spare", False),
                       ready=bool(getattr(worker, "ready", None) and worker.ready.is_set()),
                       preparation=getattr(worker, "preparation", {}))
            try:
                import psutil
                # Not its children: finding them walks every process on the PC, on each step of every turn, with the
                # pool held (a quarter of what the live service did on 15 Dec), and nothing read them.
                row["rssBytes"] = psutil.Process(worker.process.pid).memory_info().rss
            except Exception as exc:
                row["measurementError"] = type(exc).__name__
            rows.append(row)
    return {"at": time.time(), "maxProjects": count, "idleLimitSeconds": idle, "workers": rows}


def _record():
    from .durability import atomic_write_json
    try:
        root = Path(os.environ.get("NEYVIA_UI_STATE_ROOT") or Path.cwd())
        # Startup checks run from the signed backend without a UI state folder.
        # Even a diagnostic file there breaks verification on the next update.
        if (root / "backend-bundle-manifest.json").is_file():
            return
        atomic_write_json(root / ".agent_control/neyvia_agent/warm-sessions.json", snapshot())
    except OSError:
        pass  # diagnostic I/O never substitutes for a turn's real receipt


def turn_bindings(root, session_id, bindings):
    """Rebind a retained MCP gateway before the next serialized turn."""
    if not _is_worker:
        return bindings
    import hashlib
    from .durability import atomic_write_json
    name = hashlib.sha256(session_id.encode()).hexdigest()[:24]
    path = Path(root) / ".agent_control/neyvia_agent/warm" / (name + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {k: v for k, v in bindings.items() if k in CONTEXT_KEYS})
    return {"NEYVIA_WARM_CONTEXT_FILE": str(path)}


def refresh_turn_context():
    """MCP side: refresh only host-written task context; never widen CLI grants."""
    global _context_stamp
    path = os.environ.get("NEYVIA_WARM_CONTEXT_FILE")
    if not path:
        return False
    raw = Path(path).read_text(encoding="utf-8")
    if raw == _context_stamp:
        return False
    bindings = json.loads(raw)
    if not isinstance(bindings, dict) or set(bindings) - CONTEXT_KEYS:
        raise ValueError("Invalid native turn context binding.")
    for key in CONTEXT_KEYS:
        os.environ[key] = str(bindings.get(key) or "")
    _context_stamp = raw
    return True


class CodexConnection:
    """One owned app-server, with fresh task/thread state on every call."""
    def __init__(self, command, config_args, cwd, policy):
        self.key = _codex_key(command, config_args, cwd, policy)
        self.initialized = False
        self.thread_id = ""
        self.last_turn_id = ""
        self.total_usage = None
        self.mcp_status = {}
        self.incoming = queue.Queue()
        self.too_long = False  # stopped for a message without an end
        self.process = subprocess.Popen([command, "app-server", "--stdio", *config_args], cwd=str(cwd),
            env=agent_env(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, start_new_session=os.name != "nt",
            **hidden_windows_subprocess_kwargs(new_process_group=True))
        self.readers = []
        for name in ("stdout", "stderr"):
            thread = threading.Thread(target=self._drain, args=(name,), daemon=True)
            thread.start()
            self.readers.append(thread)

    def _drain(self, name):
        from .connected_sessions.codex_host import MessageTooLong, whole_lines
        try:
            for line in whole_lines(getattr(self.process, name)):
                self.incoming.put((name, line))
        except MessageTooLong:
            self.too_long = True
            stop_owned_process(self.process)
        finally:
            self.incoming.put((name, None))

    def stop(self):
        # A dead parent can leave owned descendants. Use its retained Popen
        # lifetime handle and preserve the existing tree check's actual result.
        stopped = stop_owned_process(self.process)
        for reader in self.readers:
            reader.join(timeout=1)
        return stopped


def _codex_key(command, config_args, cwd, policy):
    import hashlib
    from .neyvia_memory_tools import launcher_context
    from .task_memory import storage_directory
    prefixes = ("CODEX", "OPENAI", "CLIPROXY", "NEYVIA_AUTH", "NEYVIA_BROKER", "SSL_CERT")
    names = {"HOME", "USERPROFILE", "PATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
    auth = {k: v for k, v in os.environ.items() if k in names or k.startswith(prefixes)}
    memory = launcher_context(cwd, project=cwd)
    # A retained model thread has already seen its account's memory. Fresh MCP
    # task bindings alone cannot remove that history when the account/scope
    # changes. Bind retention to the admitted memory identity, not source_id
    # (which changes every turn and is deliberately refreshed in the gateway).
    auth["memoryScope"] = ([str(memory.root), memory.owner, str(memory.project_path),
        memory.channel, memory.provider_export_authorized] if memory is not None else None)
    auth["memoryStore"] = str(storage_directory())
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for name in ("auth.json", "config.toml"):
        try:
            stat = (home / name).stat()
            auth["file:" + name] = [stat.st_mtime_ns, stat.st_size]
        except OSError:
            pass
    digest = hashlib.sha256(json.dumps(auth, sort_keys=True).encode()).hexdigest()
    return command, tuple(config_args), str(cwd), policy, digest


def warm_chats():
    """How many chats of one project keep their Codex connection between turns. One made every return to a chat
    after another one a cold start (10-100 s, 2 Nov); NEYVIA_WARM_CHATS=1 is the earlier behaviour."""
    value = int(os.environ.get("NEYVIA_WARM_CHATS", "2"))
    if not 1 <= value <= 4:
        raise ValueError("Warm chats must be 1..4.")
    return value


def codex_connection(command, config_args, cwd, policy):
    key = _codex_key(command, config_args, cwd, policy)
    retired, reuse = [], None
    if _is_worker:
        with _lock:
            # Only this chat's own connection is ever reused: the key binds its grants, account, store and chat.
            reuse = next((c for c in _codex_idle if c.key == key), None)
            if reuse is not None:
                _codex_idle.remove(reuse)
            elif len(_codex_idle) >= warm_chats():
                retired.append(_codex_idle.pop(0))  # stop before starting another: the process bound is real
        for old in retired:
            old.stop()
        if reuse is not None:
            if reuse.process.poll() is None:
                return reuse
            reuse.stop()
    return CodexConnection(command, config_args, cwd, policy)


def release_codex(connection, *, reusable):
    if not (_is_worker and reusable and connection.process.poll() is None):
        return connection.stop()
    with _lock:
        _codex_idle.append(connection)
        retired = _codex_idle[:-warm_chats()]
        del _codex_idle[:-warm_chats()]
    for old in retired:
        old.stop()
    return False  # A retained warm connection has deliberately not been stopped.


def _mirror_ready(worker):
    """Import-only, idle and unbound. Job settings are checked separately at admission."""
    if (not worker.spare or worker.busy or worker.retiring or worker.process.poll() is not None
            or not worker.ready.is_set()):
        return False
    prep = worker.preparation
    return ((not worker.sdk_imports or "sdkImportMs" in prep)
            and prep.get("status") == "imports-only" and prep.get("bindingsRetained") is False
            and prep.get("startupContextKeys") == ["NEYVIA_UI_STATE_ROOT"]
            and prep.get("connection", {}).get("status") == "deferred")


def _expired(now, idle, pressure):
    """Idle workers whose time is up. The spare has no idle limit of its own, since one that idled out was started
    again at once; it ends with memory pressure or when nobody is around (caller holds the pool lock)."""
    global _spare_rest, _spare_after
    expired = []
    kept_sdk = False
    sdk_ready = now < _sdk_until and any(getattr(w, "sdk_imports", False) and _mirror_ready(w) for w in _workers)
    for worker in _workers:
        if worker.busy:
            continue
        spare = getattr(worker, "spare", False)
        idled = now >= _spare_until if spare else now - worker.used >= idle
        # A first SDK spare can overlap the startup spare. Only the unused,
        # unbound fallback idles out, and only after its replacement is ready.
        if sdk_ready and spare and not worker.sdk_imports and _mirror_ready(worker):
            idled = True
        if spare and getattr(worker, "sdk_imports", False) and not worker.retiring:
            idled = idled or now >= _sdk_until or (kept_sdk and now >= _pair_until)
            if not idled and worker.process.poll() is None:
                kept_sdk = True
        if worker.retiring or pressure or idled or worker.process.poll() is not None:
            if spare and not worker.retiring and not idled:  # pressure, or it died by itself: do not start over at once
                _spare_rest = min(SPARE_REST_MAX_SECONDS, max(SPARE_REST_SECONDS, _spare_rest * 2))
                _spare_after = now + _spare_rest
            worker.retiring = True  # exclude from reuse before releasing the pool lock
            expired.append(worker)
    return expired


def _reap():
    while True:
        time.sleep(REAP_SECONDS)
        _, idle = limits()
        with _lock:
            expired = _expired(time.monotonic(), idle, _low_memory()) if _workers else []
        for worker in expired:
            if worker.stop():
                with _lock:
                    if worker in _workers:
                        _workers.remove(worker)
        if expired:
            _record()
        # Pressure can clear without another Send. Keep one spare, retiring
        # only the oldest idle chat when the retained-process bound is full.
        _schedule_spare()


def _someone_is_here():
    """A turn, an opened project or typing: the spare is worth keeping for a while from now."""
    global _spare_until
    _spare_until = time.monotonic() + SPARE_KEEP_SECONDS


def _start_reaper():
    global _reaper_started
    if not _reaper_started:
        threading.Thread(target=_reap, name="neyvia-warm-idle", daemon=True).start()
        _reaper_started = True


def _sdk_imports_enabled(env):
    return (sys.platform == "darwin" and env.get("NEYVIA_PRIVATE_MAC") == "1"
            and env.get("NEYVIA_MAC_SDK_IMPORTS") == "1")


def _sdk_spare_settings(env):
    # Idle imports need interpreter settings, token tables and the existing isolation flags.
    # The complete job environment still arrives only on admission through Worker.run.
    keep = {
        "HOME", "USER", "PATH", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
        "PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "PYTHONDONTWRITEBYTECODE",
        "PYTHONNOUSERSITE", "PYTHONUTF8", "PYTHONUNBUFFERED", "PYTHONIOENCODING",
        "TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR", "NO_PROXY", "no_proxy",
        "NEYVIA_PRIVATE_MAC", "NEYVIA_MAC_SDK_IMPORTS", "NEYVIA_UI_STATE_ROOT",
        "NEYVIA_STREAM_EVENTS", "NEYVIA_NO_NETWORK_JOIN", "NEYVIA_WALLED",
        "NEYVIA_PROOF_CREDENTIAL_GUARD", "NEYVIA_NO_COMPONENT_SYNC",
    }
    return {name: value for name, value in env.items() if name in keep}


def _sdk_defaults_match(env):
    # Import-time flags in openai.__init__ and agents._debug must never shadow
    # an explicit turn setting. The SDK reads the trace switch on first use.
    return env.get("OPENAI_AGENTS_DISABLE_TRACING") == "1" and not any(name in env for name in (
        "OPENAI_AGENTS_DONT_LOG_MODEL_DATA", "OPENAI_AGENTS_DONT_LOG_TOOL_DATA",
        "OPENAI_LOG", "OPENAI_API_TYPE", "OPENAI_API_VERSION", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_AD_TOKEN"))


def start_spare(root, env=None):
    """Service-start hook: prepare one unbound interpreter off the request path."""
    global _spare_settings, _closing
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("Spare workspace must be an existing service root.")
    selected = _preparation_env(root, os.environ if env is None else env)
    # The first spare stays generic until a private local chat is used.
    selected.pop("NEYVIA_MAC_SDK_IMPORTS", None)
    with _lock:
        _closing = False
        _spare_settings = (root, selected)
        _someone_is_here()
        _start_reaper()
    return _schedule_spare()


def local_model_loaded():
    """An explicit local load can prepare imports in a free slot before the first Send."""
    global _sdk_until
    if (sys.platform != "darwin" or os.environ.get("NEYVIA_PRIVATE_MAC") != "1"
            or os.environ.get("NEYVIA_MAC_SDK_IMPORTS", "1") != "1"):
        return False
    with _lock:
        if (_is_worker or _closing or not _spare_settings or len(_workers) >= limits()[0]
                or _low_memory(SPARE_ROOM_GB, require_reading=True)):
            return False
        _someone_is_here()
        _sdk_until = max(_sdk_until, time.monotonic() + 600.0)
        return _schedule_spare(free_only=True)


def _spare_target_met(count):
    """Called under the pool lock. Extra spares only fill genuinely free slots."""
    spares = [w for w in _workers if w.spare and not w.retiring]
    if not spares:
        return False
    # Keep the startup spare available while the local SDK imports. Never
    # claim another slot if the owner disabled retention or memory is tight.
    if (len(_workers) < count and len(spares) == 1 and not spares[0].sdk_imports
            and time.monotonic() < _sdk_until):
        return _low_memory(SPARE_ROOM_GB, require_reading=True)
    if (len(_workers) >= count or len(spares) >= 2 or time.monotonic() >= _pair_until):
        return True
    if any(not w.sdk_imports or not w.ready.is_set() or w.busy or w.process.poll() is not None
           or "sdkImportMs" not in w.preparation for w in spares):
        return True
    return _low_memory(SPARE_ROOM_GB, require_reading=True)


def _schedule_spare(*, free_only=False):
    global _spare_thread
    from .local_network_policy import LocalOnlyError, enabled
    if enabled():
        return False  # refused anyway; the reaper asks again and starts one once Local only is off

    def covered(count):
        # Recheck at each lock acquisition. An optional load must never
        # displace a worker if foreground use took the slot in the meantime.
        return (free_only and (len(_workers) >= count or time.monotonic() >= _sdk_until
                               or _low_memory(SPARE_ROOM_GB, require_reading=True))) or _spare_target_met(count)

    with _lock:
        count, _ = limits()
        now = time.monotonic()
        if (_closing or _is_worker or not _spare_settings or not count
                or now < _spare_after or now >= _spare_until
                or covered(count)
                or _low_memory(SPARE_ROOM_GB)
                or len(_workers) >= count and not any(not w.busy and not w.retiring for w in _workers)
                or _spare_thread is not None and _spare_thread.is_alive()):
            return False
        def prepare():
            retired = None
            with _lock:
                count, _ = limits()
                if (_closing or not _spare_settings or not count
                        or covered(count) or _low_memory()):
                    return
                if len(_workers) >= count:
                    free = [w for w in _workers if not w.busy and not w.retiring]
                    if not free:
                        return
                    retired = min(free, key=lambda w: w.used)
                    retired.retiring = True
            # Stop outside the pool lock; a background refill must never make
            # Send wait for an idle interpreter's process-tree shutdown.
            if retired is not None:
                if not retired.stop():
                    return
                with _lock:
                    if retired in _workers:
                        _workers.remove(retired)
            with _lock:
                count, _ = limits()
                if (_closing or not _spare_settings or len(_workers) >= count
                        or covered(count) or _low_memory()):
                    return
                root, env = _spare_settings
                if time.monotonic() < _sdk_until:
                    env = _sdk_spare_settings(env)
                    env["NEYVIA_MAC_SDK_IMPORTS"] = "1"
                    env["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
                if free_only and not _sdk_imports_enabled(env):
                    return
                try:
                    worker = Worker(root, dict(env), spare=True)
                except LocalOnlyError:
                    return  # it was turned on just now
                _workers.append(worker)
            _record()
        _spare_thread = threading.Thread(target=prepare, name="neyvia-warm-spare", daemon=True)
        _spare_thread.start()
        return True


def _claim(cwd, env, *, reserve):
    global _spare_rest
    count, _ = limits()
    key = str(Path(cwd).resolve()).casefold()
    retired = None
    with _lock:
        _someone_is_here()
        if not count:
            return None
        if not reserve and any(w.cwd.casefold() == key and w.busy for w in _workers):
            return None
        worker = next((w for w in _workers if w.cwd.casefold() == key and not getattr(w, "spare", False) and not w.busy
                       and not w.retiring and w.process.poll() is None), None)
        if worker is None:
            if _low_memory():
                return None
            worker = next((w for w in _workers if getattr(w, "spare", False) and not w.busy
                           and not w.sdk_imports  # reserved for one private read-only mirror only
                           and not w.retiring and w.process.poll() is None), None)
            if (not reserve and _spare_settings and sys.platform == "darwin"
                    and os.environ.get("NEYVIA_PRIVATE_MAC") == "1"):
                # Merely opening a project need not bind the spare to it. A
                # read-only send will run in a new mirror, not this directory.
                if worker is None:
                    _schedule_spare()
                return worker
            if worker is not None:
                worker.cwd = str(Path(cwd).resolve())
                worker.spare = False
                worker.adopted = True
                _spare_rest = 0.0  # it lived long enough to be used
                worker.used = time.monotonic()
        if worker is None:
            if len(_workers) >= count:
                free = [w for w in _workers if not w.busy and not w.retiring]
                if not free:
                    return None  # active calls never get evicted to make room
                retired = min(free, key=lambda w: w.used)
                if not retired.stop():
                    raise RuntimeError("Prior native worker termination is unconfirmed; no replacement was started.")
                _workers.remove(retired)  # release the slot only after verified tree termination
            worker = Worker(cwd, env, pending=reserve)
            _workers.append(worker)
        worker.busy = reserve
        if reserve:
            worker.used = time.monotonic()
        _start_reaper()
        _record()
        return worker


def prewarm(cwd, env=None):
    """Start imports beside the authoritative read, never a model turn/tool action."""
    from .local_network_policy import enabled
    if enabled():
        return False
    key = str(Path(cwd).resolve()).casefold()
    with _lock:
        if key in _primed:
            return False  # background reads must not keep/recreate idle workers
        if len(_primed) >= 128:
            _primed.pop(next(iter(_primed)))
        _primed[key] = True
        worker = _claim(cwd, dict(env or os.environ), reserve=False)
        if worker is None:
            _primed.pop(key, None)
        return worker is not None


def keep_warm(cwd, env=None):
    """Someone is typing in a chat of this project: keep its interpreter, and the Codex connection it retains, from
    idling out; after it did, start the interpreter again. Imports only, never a model turn or a busy worker; the
    memory-pressure and project bounds of every other start still apply (typing_prepare.py)."""
    key = str(Path(cwd).resolve()).casefold()
    with _lock:
        _someone_is_here()
        worker = next((w for w in _workers if w.cwd.casefold() == key and not w.retiring
                       and w.process.poll() is None), None)
        if worker is not None:
            if not worker.busy:
                worker.used = time.monotonic()
            return "busy" if worker.busy else "kept"
        _primed.pop(key, None)  # the earlier start idled out: a person typing here may start it once more
    return "started" if prewarm(cwd, env) else "not started"


def _recovery_cli_selection(args, recovery):
    manifest = None
    if recovery is not None:
        from .native_access import validate_grant_names, write_grant_file
        tools, directory, scope_root = recovery
        validate_grant_names(tools)
        # Override only the host-constructed Native CLI selection. This is
        # sourced from the admitted parent snapshot, not the child environment.
        args = list(args)
        if len(args) < 4 or args[1:3] != ["-m", "grant_agent.neyvia_agent_cli"] or not args[3].startswith("--prompt-file="):
            raise ValueError("Recovery expected the host Native CLI launcher")
        cleaned = []
        selected = []
        empty = False
        i = 0
        while i < len(args):
            if args[i] == "--native-mutation-tool":
                if i + 1 >= len(args) or empty:
                    raise ValueError("Malformed Native mutation tool argument")
                validate_grant_names([args[i + 1]])
                selected.append(args[i + 1])
                i += 2
            elif args[i] == "--no-native-mutation-tools":
                if empty or selected:
                    raise ValueError("Ambiguous Native mutation tool selection")
                empty = True
                i += 1
            elif args[i].startswith(("--native-mutation-tool", "--no-native-mutation-tools=")):
                raise ValueError("Unexpected Native mutation tool selection")
            else:
                cleaned.append(args[i])
                i += 1
        validate_grant_names(selected)
        if tools:
            manifest = write_grant_file(directory, tools, scope_root=scope_root)
            args = cleaned + ["--native-mutation-tools-file", str(manifest)]
        else:
            args = cleaned + ["--no-native-mutation-tools"]
    return args, manifest


def capture(args, *, cwd, timeout, extra_env, on_event=None):
    args, manifest = _recovery_cli_selection(args, _recovery_launch_tools.get())
    try:
        return _capture(args, cwd=cwd, timeout=timeout, extra_env=extra_env, on_event=on_event)
    finally:
        if manifest is not None:
            from .native_access import remove_grant_file
            remove_grant_file(manifest)


def _mirror_spare(project, env):
    """Claim an unused, unbound interpreter for one private read-only turn."""
    global _sdk_until, _pair_until
    if (sys.platform != "darwin" or os.environ.get("NEYVIA_PRIVATE_MAC") != "1"
            or env.get("NEYVIA_LOCAL_SERVER") != "neyvia-metal" or not env.get("NEYVIA_METAL_SOCKET")):
        return None
    with _lock:
        if _closing or not _spare_settings or not limits()[0] or _low_memory():
            return None
        _someone_is_here()
        # Count overlap on this route only. Keep neither chat identity nor
        # job settings. One-use spares still require independent admission.
        if os.environ.get("NEYVIA_MAC_SDK_IMPORTS", "1") == "1" and _sdk_defaults_match(env):
            now = time.monotonic()
            _sdk_until = now + 600.0
            if any(w.busy and not w.retiring and getattr(w, "mirror_turn", False) for w in _workers):
                _pair_until = now + 45.0
        for worker in sorted(_workers, key=lambda w: not getattr(w, "sdk_imports", False)):
            if not _mirror_ready(worker):
                continue
            if worker.sdk_imports and not _sdk_defaults_match(env):
                continue
            worker.cwd = str(project)
            worker.mirror_turn = True
            worker.spare = False
            worker.adopted = True
            worker.busy = True
            worker.used = time.monotonic()
            _record()
            return worker
        return None


def _finish_mirror(worker):
    # Mark as retiring before releasing the slot, including on cancellation.
    # A worker whose exit is unconfirmed stays excluded for the reaper.
    with _lock:
        worker.retiring = True
    stopped = False
    try:
        stopped = worker.stop()
    finally:
        with _lock:
            worker.busy = False
            if stopped and worker in _workers:
                _workers.remove(worker)
    if not stopped:
        raise RuntimeError("The read-only worker's exit could not be confirmed.")


def _said(args, name):
    """What a turn's command line names for ``name``: every time it does."""
    return [str(args[index + 1]) for index, word in enumerate(args[:-1]) if word == name] + [
        str(word).partition("=")[2] for word in args if str(word).startswith(name + "=")]


def runs_here(args, env):
    """Whether the model of this turn is on this computer, by what the worker itself is told: the provider and the server it
    asks. A model that a server here only passes on has another provider or no NEYVIA_LOCAL_SERVER (local_models)."""
    from .chat_sharing import LOCAL, place
    from .local_network_policy import model_address_stays_here
    said = [_said(args, name) for name in ("--provider-id", "--model", "--base-url")]
    if any(len(named) != 1 for named in said):
        return False
    (provider,), (model,), (server,) = said
    return (provider == LOCAL and bool(env.get("NEYVIA_LOCAL_SERVER")) and not env.get("NEYVIA_METAL_SOCKET")
            and place("neyvia-agent|local|" + model) == LOCAL and model_address_stays_here(server))


def _why_not_here(args, env):
    from urllib.parse import urlsplit
    model, server = ((_said(args, name) or [""])[0] for name in ("--model", "--base-url"))
    either = "or turn off Keep everything on this PC in Settings, Privacy."
    if env.get("NEYVIA_METAL_SOCKET"):
        return (f"{model} runs in Neyvia's own model engine, which does not work yet while everything is kept on this PC, so nothing was sent. "
                f"Choose a model from another program on this PC, such as Ollama, {either}")
    try:
        by_name = (urlsplit(server).hostname or "").rstrip(".") == "localhost"
    except ValueError:
        by_name = False
    if env.get("NEYVIA_LOCAL_SERVER") and by_name:
        return (f"The address of the server for {model} says localhost, and while everything is kept on this PC Neyvia looks up no names, so nothing "
                f"was sent. Write 127.0.0.1 instead of localhost in that address, {either}")
    return (f"Everything is kept on this PC, and {model or 'this model'} does not run on it, so nothing was sent. "
            f"Choose a model that runs on this PC, {either}")


def _capture(args, *, cwd, timeout, extra_env, on_event=None):
    from .local_network_policy import child_start, enabled, local_worker_start, refuse
    from .saved_keys import without
    env = {**without(os.environ), **extra_env}
    if enabled():
        if not runs_here(args, env):
            refuse(_why_not_here(args, env))
        with local_worker_start():
            return _run_in_worker(args, env, cwd=cwd, timeout=timeout, extra_env=extra_env, on_event=on_event, here=True)
    with child_start():
        pass  # a worker that runs already is refused like a new program: Local only may be on since the settings were lost
    return _run_in_worker(args, env, cwd=cwd, timeout=timeout, extra_env=extra_env, on_event=on_event)


def _run_in_worker(args, env, *, cwd, timeout, extra_env, on_event=None, here=False):
    project = Path(cwd).resolve()
    ephemeral = (project.name == "workspace" and project.parent.name.startswith("neyvia-readonly-")
                 and project.parent.parent.name == "read_only_workspaces"
                 and project.parent.parent.parent.name == ".agent_control")
    # A retained worker's Windows cwd keeps this disposable mirror open after
    # the turn. The owner must finish its process before the mirror can close.
    worker = _mirror_spare(project, env) if ephemeral else _claim(cwd, env, reserve=True)
    if worker is None and here:
        # Local only is on: the turn has no other program than a worker, so it gets one of its own that ends with it.
        worker = Worker(cwd, env)
        worker.busy = True
        with ends_with_neyvia(worker.process):
            try:
                return worker.run(args, env, timeout, on_event)
            finally:
                worker.busy = False
                worker.stop()
    if worker is None:
        # Explicit capacity path uses the same CLI and grant, not another model.
        from .web_backend import _run_process_capture
        if on_event:
            on_event({"kind": "runtime.progress", "message": "Starting the selected model", "data": {"eventType": "worker.cold"}})
        return _run_process_capture(args, cwd=cwd, timeout=timeout, extra_env=extra_env, on_event=on_event)
    try:
        if on_event:
            on_event({"kind": "runtime.progress", "message": "", "data": {
                "eventType": "worker.adopted" if worker.adopted else "worker.retained",
                "pid": worker.process.pid, "ready": worker.ready.is_set(),
                "prepared": worker.ready.is_set() and worker.preparation.get("status") == "prepared",
                "preparation": dict(worker.preparation)}})
        worker.adopted = False
        _schedule_spare()
        return worker.run(args, env, timeout, on_event)
    finally:
        try:
            if ephemeral:
                _finish_mirror(worker)
            else:
                with _lock:
                    worker.busy = False
                    worker.used = time.monotonic()
        finally:
            _schedule_spare()
            _record()


@contextlib.contextmanager
def ends_with_neyvia(process):
    """A turn's own program ends with Neyvia, as a worker does: nobody could see it, answer it or stop it any more."""
    with _lock:
        _turns_own.add(process)
        ending = _closing
    if ending:
        stop_owned_process(process)
    try:
        yield
    finally:
        with _lock:
            running = process in _turns_own
            _turns_own.discard(process)
        while _closing and not running:
            time.sleep(0.5)  # close() ended it. Not the turn's result: see Worker.run


def close():
    global _closing, _spare_settings, _sdk_until, _pair_until
    with _lock:
        _sdk_until = _pair_until = 0.0
        _closing = True
        _spare_settings = None
        owned = list(_workers)
        _workers.clear()
        idle = list(_codex_idle)
        _codex_idle.clear()
        others = list(_turns_own)
        _turns_own.clear()
    stops = [threading.Thread(target=stop, args=args, daemon=True) for stop, args in
             [*((worker.stop, ()) for worker in owned), *((stop_owned_process, (process,)) for process in others)]]
    for stop in stops:
        stop.start()  # together: the service leaves within seconds, however many turns are running
    for stop in stops:
        stop.join()
    for connection in idle:
        connection.stop()


atexit.register(close)


def _prepare_static_definitions():
    """Warm bundled code and exact render inputs. Never open a turn or bind a tool."""
    package = Path(__file__).resolve().parent
    runtime = package.parents[2] / "runtime"
    library = runtime / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
    allowed = (library, library / "lib-dynload", library / "site-packages", package.parent)
    if (Path(sys.executable).resolve().parent != runtime / "bin"
            or any(str(folder) not in sys.path or folder.resolve() != folder for folder in allowed)
            or any(list(getattr(sys.modules[name], "__path__", ())) != [str(path)]
                   for name, path in (("grant_agent", package), ("grant_agent.cl", package / "cl"),
                                      ("neyvia_cl", package.parent / "neyvia_cl")) if name in sys.modules)):
        return False

    original = sys.path
    entries = tuple(original)
    try:
        # Keep cwd, any workspace and unbundled packages out of the import path.
        sys.path = [str(folder) for folder in allowed]
        import httpcore  # noqa: F401
        from . import intent_brief, tool_doors
        from .cl import integration  # noqa: F401
        from .cl.protocol import Protocol
        from .neyvia_manuals import compiled_index_lines
        # The worker rechecks source stamps, manifest, current policy and
        # permissions on admission. These are the existing process caches.
        Protocol._effect_sources()
        compiled_index_lines()
        intent_brief.manual_note()
        tool_doors.table()
        return True
    finally:
        original[:] = entries
        sys.path = original


def _import_bundled_validator():
    """Import the packaged validator in an idle SDK spare, before it can accept work."""
    runtime = Path(__file__).resolve().parents[3] / "runtime"
    library = runtime / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
    sites = library / "site-packages"
    allowed = (library, library / "lib-dynload", sites)
    if (Path(sys.executable).resolve().parent != runtime / "bin"
            or any(str(folder) not in sys.path or folder.resolve() != folder for folder in allowed)):
        return False

    original = sys.path
    entries = tuple(original)
    try:
        # Never search the working directory or a workspace for imports.
        sys.path = [str(folder) for folder in allowed]
        from importlib.util import find_spec
        expected = sites / "jsonschema" / "__init__.py"
        spec = find_spec("jsonschema")
        if spec is None or spec.origin != str(expected) or expected.resolve() != expected:
            return False
        from jsonschema import Draft202012Validator  # noqa: F401
        return True
    finally:
        original[:] = entries
        sys.path = original
        if sys.path is not original or tuple(sys.path) != entries:
            raise RuntimeError("Unexpected import path change in an unbound spare")


def _serve():
    global _is_worker
    from .local_network_policy import enabled, install_for_worker
    install_for_worker()
    _is_worker = True
    # `python -m` executes this as __main__; imports inside the agent must see
    # the same connection cache, not a second unmarked module instance.
    sys.modules["grant_agent.warm_sessions"] = sys.modules[__name__]
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    # Import while the person reads the project, not after they press Send.
    from .neyvia_agent_cli import main
    from . import neyvia_agent  # noqa: F401
    from .outgoing import follow_this_computer
    follow_this_computer()  # a kept worker outlives a change of network
    from .process_tree import quicken_psutil
    quicken_psutil()
    from .cl.tokens import count_tokens
    count_tokens(" ")  # token tables load while the project is opening (an empty text returns before loading them)
    wire = sys.stdout

    class Output:
        def __init__(self, name):
            self.name = name

        def write(self, text):
            wire.write(json.dumps({"type": self.name, "text": text}, ensure_ascii=True) + "\n")
            wire.flush()
            return len(text)

        def flush(self):
            wire.flush()

    preparation = {"status": "imports-only", "bindingsRetained": False}
    # Preparation never borrows a chat's authority or task bindings. Its loop
    # remains the CLI's worker_runner, so prepared caches and sockets stay live.
    try:
        prewarm_agent = getattr(neyvia_agent, "prewarm_agent", None)
        if os.environ.pop("NEYVIA_WORKER_TURN_PENDING", "") == "1":
            # A turn is already waiting on stdin. Let its own route load the
            # client it needs instead of warming a speculative provider first.
            preparation["connection"] = {"status": "deferred"}
        elif sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1":
            # A spare has no model choice. Defer provider clients and network
            # warm-up until an actual turn supplies its authorized route.
            with contextlib.redirect_stdout(Output("stdout")), contextlib.redirect_stderr(Output("stderr")):
                import openai.resources.chat.completions  # noqa: F401
                import openai.resources.responses  # noqa: F401
                if _sdk_imports_enabled(os.environ):
                    # Import only. No provider, session, model, trace processor, tools or gateway.
                    started = time.perf_counter()
                    from agents import Runner, SQLiteSession  # noqa: F401
                    from agents.stream_events import RawResponsesStreamEvent, RunItemStreamEvent  # noqa: F401
                    preparation["sdkImportMs"] = round((time.perf_counter() - started) * 1000, 3)
                    started = time.perf_counter()
                    if _import_bundled_validator():
                        preparation["schemaImportMs"] = round((time.perf_counter() - started) * 1000, 3)
                        started = time.perf_counter()
                        if _prepare_static_definitions():
                            preparation["staticImportMs"] = round((time.perf_counter() - started) * 1000, 3)
            preparation["connection"] = {"status": "deferred"}
        elif enabled():
            preparation["connection"] = {"status": "local-only"}
        elif callable(prewarm_agent):
            root = Path(os.environ.get("NEYVIA_UI_STATE_ROOT") or Path.cwd()).resolve()
            config = neyvia_agent.NeyviaAgentConfig(root=root, control_root=root,
                session_id="native-spare", provider_id="opencode-go", model="deepseek-v4.1-flash",
                base_url="https://opencode.ai/zen/go/v1", api_key_env="OPENCODE_GO_API_KEY",
                transport="chat-completions", permission_mode="read-only", native_mutation_tools=(),
                enable_specialists=False, situation_interface=True)
            with contextlib.redirect_stdout(Output("stdout")), contextlib.redirect_stderr(Output("stderr")):
                preparation = neyvia_agent.worker_runner().run(prewarm_agent(config))
    except Exception as exc:
        preparation = {"status": "failed", "exceptionType": type(exc).__name__, "bindingsRetained": False}
    preparation["startupContextKeys"] = sorted(_TURN_ENV_KEYS.intersection(os.environ))
    wire.write(json.dumps({"type": "ready", "preparation": preparation}) + "\n")
    wire.flush()

    for line in sys.stdin:
        job = json.loads(line)
        original = dict(os.environ)
        os.environ.clear()
        os.environ.update(job["env"])
        original_cwd = Path.cwd()
        code = 0
        try:
            with contextlib.redirect_stdout(Output("stdout")), contextlib.redirect_stderr(Output("stderr")):
                try:
                    os.chdir(job.get("cwd") or original_cwd)
                    if os.environ.get("NEYVIA_STREAM_EVENTS") == "1":
                        print("FLUXIO_EVENT:" + json.dumps({"kind": "runtime.progress", "message": "", "data": {
                            "eventType": "worker.turn_start", "pid": os.getpid(), "cwd": str(Path.cwd()),
                            "boundContextKeys": sorted(CONTEXT_KEYS.intersection(os.environ))}}), flush=True)
                    code = main(job["args"])
                except SystemExit as exc:
                    code = exc.code or 0
                except Exception:
                    import traceback
                    traceback.print_exc()
                    code = 1
        finally:
            os.chdir(original_cwd)
            os.environ.clear()
            os.environ.update(original)
        wire.write(json.dumps({"type": "done", "code": code}) + "\n")
        wire.flush()


if __name__ == "__main__":
    _serve()
