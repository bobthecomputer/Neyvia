"""Fail-closed input-desktop observation for isolated computer-use sessions.

The observer binds a fresh thread to the input desktop. It never switches the
desktop, sends input, activates a window, or reads window titles. Its sole
mutation is emergency hiding of a window that an agent's own program opened
outside containment.

A window that Neyvia opened for the person (a link, a sign-in, a file picker) is
theirs, like any other program's. A window of some other child of this service is
never touched either, but computer use waits until it is closed, because nothing
says whose it is.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import copy
import json
import os
from pathlib import Path
import queue
import threading
import time
import psutil
from .process_tree import light_pairs
from .person_windows import opened_for_the_person, own_dialog_open


def _process_birth(pid):
    """Process identity; stale Toolhelp parent PIDs never grant ownership."""
    try:
        # Existing psutil also reads system process metadata when Windows
        # sandbox ACLs deny OpenProcess; no privilege or token change.
        return psutil.Process(int(pid)).create_time()
    except psutil.NoSuchProcess:
        return None
    except psutil.AccessDenied as exc:
        raise RuntimeError("process_identity_unavailable") from exc


def refusal(receipt):
    """Why a receipt that is not ok refuses the agent: the names of what tripped the guard, or what waits_for says."""
    return (",".join(sorted(receipt.get("violations") or {})) or waits_for(receipt) or receipt.get("transient")
            or "guard_not_ready")


WAITS = "Computer use waits: "


def waits_for(receipt):
    """What the person can do when only a window that nobody can place is in the way; "" otherwise."""
    windows = receipt.get("unplaced_windows") or []
    if receipt.get("violations") or not windows:
        return ""
    names = ", ".join(sorted({str(row.get("program") or "a program") for row in windows})[:3])
    return (WAITS + f"a window is open on this PC's screen ({names}), and Neyvia cannot tell whether an agent "
            "or the person opened it, so it left it alone. Close that window. If the session is paused, press Give back.")


# Upper bound for one observation barrier (see snapshot).
SNAPSHOT_BARRIER_S = 10.0


class ZeroDisturbanceGuard:
    def __init__(self, owner_pid=None, external_log=None, poll_ms=10):
        self.owner_pid = int(owner_pid or os.getpid())
        self.external_log = Path(external_log or Path.home() / "Projects/plans/logs/window-guard.jsonl")
        self.poll_ms = max(1, int(poll_ms))
        self._owned = {self.owner_pid}
        self._kinds = {self.owner_pid: "service"}  # see _sorted_kinds
        self._births = {self.owner_pid: _process_birth(self.owner_pid)}
        self._rejected_parent_edges = {}
        self._lock = threading.RLock()
        self._requests = queue.Queue()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._ready = threading.Event()
        self._tree_dirty = threading.Event()
        # Set when a proof barrier timed out: the observer thread was starved (another thread held the interpreter),
        # so Windows may have dropped its low-level hooks. The next pass installs them again.
        self._rehook = threading.Event()
        self._slow_barriers = 0
        self._thread = None
        self._violations = {}
        # Samples that missed an object which vanished mid-walk (a window destroyed, a process snapshot taken while
        # processes exited): counted, retried on the next pass, never a violation.
        self._missed_samples = {}
        self._samples = 0
        self._foreground_events = 0
        self._cursor_events = 0
        self._injected_keyboard_events = 0
        # Paul's dictation tags its keystrokes (owner_input_tag); they are his input, counted apart, never a violation.
        from .owner_input_tag import owner_tag
        self._owner_tag = owner_tag()
        self._owner_keyboard_events = 0
        self._injected_keyboard_log = []
        self._physical_mouse_events = 0
        self._physical_keyboard_events = 0
        self._unowned_foreground_events = 0
        self._observed_cursor_moves = 0
        self._unowned_windows = set()
        self._known_event_pids = set()
        self._last_foreground = None
        self._hooks_ready = False
        self._new_windows = set()
        self._unplaced = {}  # windows open now that nothing says whose they are; while there are any, the guard refuses
        self._shell_unplaced = {}
        self._unplaced_seen = set()
        self._program_names = {}
        self._own_console = None
        self._hidden = set()
        self._containment_log = []
        self._parked = {}
        self._bureau_leases = {}
        self._parked_observed = set()
        self._cloaked_observed = set()
        self._coverless_windows = set()
        self._baseline = None
        self._current = None
        self._external_entries = 0
        self._external_unowned_entries = 0
        self._external_unattributed_entries = 0
        self._log_offset = 0
        self._initial_log_offset = 0
        self._log_remainder = b""
        self._started = None
        self._closed = False
        self._shell_thread = None
        self._shell_ready = threading.Event()
        self._shell_samples = 0
        self._slowest_barrier_ms = 0.0

    def _fail(self, reason):
        with self._lock:
            self._violations[reason] = self._violations.get(reason, 0) + 1

    def _owns_live_pid(self, pid):
        """A registered agent program or something it started, still the same process."""
        return self._kinds.get(pid) == "agent" and pid in self._owned and _process_birth(pid) == self._births.get(pid)

    def _cannot_place(self, hwnd, pid):
        """A window of this service's own or of something it runs, which nobody opened for the person or registered."""
        kind = self._kinds.get(pid)
        if kind not in ("service", "unknown") or hwnd == self._own_console:  # the console Neyvia was started in
            return False
        return not own_dialog_open() if kind == "service" else pid not in opened_for_the_person()

    def _note_unplaced(self, hwnd, pid):
        self._unplaced_seen.add(hwnd)
        if pid not in self._program_names:
            try:
                self._program_names[pid] = psutil.Process(pid).name()
            except psutil.Error:
                self._program_names[pid] = None

    def start(self):
        if self._thread:
            return self
        self._started = time.monotonic()
        try:
            self._log_offset = self.external_log.stat().st_size
        except FileNotFoundError:
            self._log_offset = 0
        except OSError:
            self._fail("external_guard_log_unreadable")
        self._thread = threading.Thread(target=self._run, name="cua-input-guard", daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            # Still starting (a freshly booted backend can hold the GIL for seconds). Not a disturbance: every check
            # waits for the guard's own observation pass, so nothing is dispatched until the guard really runs, and
            # a thread that died reads as input_guard_not_running. A sticky fail here blocked all agents until restart.
            with self._lock:
                self._slow_starts = getattr(self, "_slow_starts", 0) + 1
        return self

    def _own(self, parents):
        """The service, everything it runs and everything registered, from one process snapshot (pid -> parent)."""
        with self._lock:
            births = {}
            for pid in self._births:
                if pid in parents:
                    try:
                        births[pid] = _process_birth(pid)
                    except RuntimeError:
                        # An owned process that is exiting can deny its identity for a moment; it grants no
                        # ownership this pass (as an exited one), and the next pass reads it again.
                        births[pid] = None
            live = {pid for pid, birth in births.items()
                    if birth is not None and birth == self._births[pid]}
            if self.owner_pid not in live:
                raise RuntimeError("owner_process_identity_unavailable")
            changed = True
            while changed:
                before = len(live)
                for pid, parent in parents.items():
                    if pid in live or parent not in live:
                        continue
                    birth = _process_birth(pid)
                    if birth is None:
                        continue  # Exited candidate grants no ownership.
                    if birth < births[parent]:
                        self._rejected_parent_edges[(pid, parent)] = {
                            "pid": pid, "parentPid": parent, "reason": "child-predates-parent"}
                        continue
                    births[pid] = birth
                    live.add(pid)
                changed = len(live) != before
            self._kinds = self._sorted_kinds(live, births, parents)
            self._owned = live
            self._births = {pid: births[pid] for pid in live}

    def _sorted_kinds(self, live, births, parents):
        """Whose windows a process shows: "agent" for a registered agent program and all it starts, "person" for what
        Neyvia opened for the person (person_windows.for_the_person) and all that starts, "service" for Neyvia's own
        process, "unknown" for anything else that Neyvia or an agent's shell runs."""
        for_person, kinds = opened_for_the_person(), {}

        def kind(pid):
            if pid in kinds:
                return kinds[pid]
            before = self._kinds.get(pid) if self._births.get(pid) == births[pid] else None
            kinds[pid] = before or ("service" if pid == self.owner_pid else "unknown")
            if pid == self.owner_pid or before == "agent":
                return kinds[pid]
            parent = parents.get(pid)
            above = kind(parent) if parent in live and births[parent] <= births[pid] else None
            if above == "agent":
                kinds[pid] = "agent"  # first: nothing an agent's program starts can become the person's
            elif above == "person" or before == "person" or pid in for_person:
                kinds[pid] = "person"
            return kinds[pid]

        for pid in live:
            kind(pid)
        return kinds

    def register_pid(self, pid):
        birth = _process_birth(pid)
        if birth is None:
            self._fail("registered_process_identity_unavailable")
            return
        with self._lock:
            self._kinds[int(pid)] = "agent"
            self._owned.add(int(pid))
            self._births[int(pid)] = birth
            self._tree_dirty.set()

    def observe_shell_desktop(self):
        """Observe Explorer's desktop too, including when input is locked."""
        if self._shell_thread is None:
            self._shell_thread=threading.Thread(target=self._run_shell,name='cua-shell-guard',daemon=True)
            self._shell_thread.start()
        if not self._shell_ready.wait(3) or not self._shell_thread.is_alive():
            self._fail('shell_desktop_observation_unavailable')
        seen=self.snapshot()
        if not seen['ok']:
            raise RuntimeError('shell_desktop_observation_failed: '+refusal(seen))

    def register_parked_window(self, hwnd, pid, receipt):
        """Register previsibility containment; never modify or activate a HWND.

        DeleteTab must have succeeded in the launcher. Geometry and styles are
        independently checked here on every sample, including subsequent moves.
        """
        hwnd, pid = int(hwnd), int(pid)
        with self._lock:
            if not hwnd or not self._owns_live_pid(pid) or not isinstance(receipt, dict):
                raise ValueError("parked_window_requires_owned_pid")
            pending = (receipt.get("route") == "agent-bureau" and receipt.get("cloaked") is True
                and receipt.get("previsibility") is True and receipt.get("taskbarRemovalPending") is True)
            member = (receipt.get('route')=='agent-bureau' and receipt.get('membershipVerified') is True
                      and receipt.get('shellCloakVerified') is True)
            if receipt.get("delete_tab_ok") is not True and not pending and not member:
                raise ValueError("parked_window_requires_delete_tab_receipt")
            if int(receipt.get("hwnd", hwnd)) != hwnd or int(receipt.get("pid", pid)) != pid:
                raise ValueError("parked_window_receipt_owner_mismatch")
            self._parked[hwnd] = {"pid": pid, "receipt": copy.deepcopy(receipt)}

    def begin_bureau_move(self, hwnd, pid):
        """Single HWND lease; never renew or lease a private desktop window."""
        hwnd, pid = int(hwnd), int(pid)
        with self._lock:
            if not hwnd or not self._owns_live_pid(pid) or hwnd in self._bureau_leases:
                raise ValueError("bureau_move_requires_new_owned_hwnd_lease")
            now = time.time()
            lease = {"hwnd": hwnd, "pid": pid, "from": now, "until": now + 3,
                     "owner": "C11g-Bureau-move", "renewable": False}
            self._bureau_leases[hwnd] = lease
            allow = self.external_log.with_name("window-guard-allow.jsonl")
            with allow.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(lease) + "\n")
            return copy.deepcopy(lease)

    def _receipt(self):
        with self._lock:
            unplaced = {**self._shell_unplaced, **self._unplaced}
            return {
                "ok": bool(self._baseline and self._hooks_ready and not self._violations and not unplaced),
                "unplaced_windows": [{"hwnd": hwnd, "pid": pid, "program": self._program_names.get(pid)}
                                     for hwnd, pid in unplaced.items()],
                "contract": "zero-disturbance-attributed-v3",
                "input_desktop_bound": bool(self._baseline),
                "observation": "continuous-events-and-samples",
                "violations": dict(self._violations),
                "missedSamples": dict(self._missed_samples),
                "baseline": copy.deepcopy(self._baseline),
                "current": copy.deepcopy(self._current),
                "samples": self._samples,
                "foreground_changes": self._foreground_events,
                "cursor_moves": self._cursor_events,
                "injected_mouse_events": self._cursor_events,
                "injected_keyboard_events": self._injected_keyboard_events,
                "owner_tagged_keyboard_events": self._owner_keyboard_events,
                "injected_keyboard_log": list(self._injected_keyboard_log),
                "input_hooks_installed": self._hooks_ready,
                "unowned_activity": {
                    "foreground_changes": self._unowned_foreground_events,
                    "new_visible_windows": len(self._unowned_windows),
                    "observed_cursor_moves": self._observed_cursor_moves,
                    "physical_mouse_events": self._physical_mouse_events,
                    "physical_keyboard_events": self._physical_keyboard_events,
                    "external_guard_entries": self._external_unowned_entries,
                    "external_guard_unattributed_entries": self._external_unattributed_entries,
                },
                "new_visible_windows": len(self._new_windows | self._unplaced_seen),
                "owned_escaped_windows_hidden": len(self._hidden),
                "containment_log": list(self._containment_log),
                "parked_window_registrations": copy.deepcopy(self._parked),
                "bureau_move_leases": copy.deepcopy(self._bureau_leases),
                "visibility_diagnostics_enabled": True,
                "shell_desktop_observed": bool(self._shell_ready.is_set() and self._shell_thread),
                "shell_desktop_samples": self._shell_samples,
                "parked_windows_observed": len(self._parked_observed),
                "contained_cloaked_windows_observed": len(self._cloaked_observed),
                "contained_coverless_windows_observed": len(self._coverless_windows),
                "owned_process_count": len(self._owned),
                "ownership": {"identity": "pid-and-creation-time", "births": dict(self._births),
                    "rejectedParentEdges": list(self._rejected_parent_edges.values()), "psutilVersion": psutil.__version__},
                "external_guard_entries": self._external_entries,
                "external_guard_log_baseline_bytes": self._initial_log_offset,
                "elapsed_ms": round((time.monotonic() - self._started) * 1000, 2) if self._started else 0,
                "slowest_barrier_ms": self._slowest_barrier_ms,
                "slow_barriers": self._slow_barriers,
                "slow_starts": getattr(self, "_slow_starts", 0),
                "closed": self._closed,
            }

    def snapshot(self):
        if not self._thread:
            self.start()
        if self._closed or not self._thread.is_alive():
            self._fail("input_guard_not_running")
            return self._receipt()
        if self._thread.is_alive() and not self._closed:
            done = threading.Event()
            self._requests.put(done)
            self._wake.set()
            started = time.monotonic()
            # Hooks record continuously; a barrier only waits for one more full
            # observation pass. On a loaded PC that pass can exceed 2 s while
            # nothing was missed, so a slow pass is measured, not a violation.
            if not done.wait(SNAPSHOT_BARRIER_S):
                # Not a disturbance but no confirmation either: this check fails (the caller dispatches nothing),
                # the hooks are installed again, and the next check stands on a fresh pass. A sticky violation here
                # stopped every agent action until restart whenever Take control live loaded the backend (L9).
                waited = round((time.monotonic() - started) * 1000, 2)
                with self._lock:
                    self._slow_barriers += 1
                    self._slowest_barrier_ms = max(self._slowest_barrier_ms, waited)
                self._rehook.set()
                self._wake.set()
                receipt = self._receipt()
                receipt.update(ok=False, transient="input_guard_snapshot_timeout")
                return receipt
            waited = round((time.monotonic() - started) * 1000, 2)
            with self._lock:
                self._slowest_barrier_ms = max(self._slowest_barrier_ms, waited)
        return self._receipt()

    check = snapshot

    def peek(self):
        """The guard's state now, without waiting for another observation pass: hooks count input as it happens and
        violations stay sticky, so a peek misses at most the window and foreground changes of one pass. Only for
        reads and for an action's before-baseline (a stale baseline can only add a pause, never hide one); the check
        after an action keeps the barrier. L9c: each agent key press waited for about nine barriers in a row, ~80% of
        its 1-5 s on a busy backend."""
        if not self._thread:
            return self.snapshot()
        if self._closed or not self._thread.is_alive():
            self._fail("input_guard_not_running")
        return self._receipt()

    def close(self):
        if not self._thread:
            self.start()
        self._stop.set()
        self._wake.set()
        self._thread.join(3)
        if self._shell_thread:
            self._shell_thread.join(3)
            if self._shell_thread.is_alive():self._fail('shell_guard_close_timeout')
        if self._thread.is_alive():
            self._fail("input_guard_close_timeout")
        self._closed = True
        return self._receipt()

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.close()

    def _record_input(self, device, flags, extra=0, target_pid=0):
        """Flags are observed by LL hooks; this never generates input. extra is the event's dwExtraInfo and
        target_pid owns the foreground window it went to: kept for untagged injected keys so a pause can name
        where they landed (Windows does not report the sender).

        An injected event is counted, not a lasting failure: a text expander, a remote desktop or a macro key on the
        person's own desktop sends them all day, and one of them stopped computer use until Neyvia restarted. The
        counters are compared before and after every action, so one that falls within an agent's action still pauses
        that session (CuaService.preservation)."""
        with self._lock:
            if device == "mouse":
                if int(flags) & 0x01:  # LLMHF_INJECTED (includes lower-integrity input).
                    self._cursor_events += 1
                else:
                    self._physical_mouse_events += 1
            elif device == "keyboard":
                if int(flags) & 0x10 and self._owner_tag and int(extra) == self._owner_tag:
                    self._owner_keyboard_events += 1
                elif int(flags) & 0x10:  # LLKHF_INJECTED.
                    self._injected_keyboard_events += 1
                    if len(self._injected_keyboard_log) < 64:
                        self._injected_keyboard_log.append({"at": round(time.time(), 3), "extraInfo": int(extra),
                                                            "foregroundPid": int(target_pid)})
                else:
                    self._physical_keyboard_events += 1

    def _record_foreground(self, hwnd, pid):
        with self._lock:
            owned = self._owns_live_pid(pid)
            if self._last_foreground is None and owned:
                self._fail("owned_foreground_at_start")
            elif self._last_foreground is not None and hwnd != self._last_foreground:
                if owned:
                    self._foreground_events += 1
                    self._fail("owned_foreground_change")
                else:
                    self._unowned_foreground_events += 1
            self._last_foreground = hwnd

    def _record_state(self, value, hide_window):
        with self._lock:
            self._record_foreground(value["foreground"], value["foreground_pid"])
            if self._baseline is None:
                self._baseline = value
            elif self._current and value["cursor"] != self._current["cursor"]:
                # Position alone cannot attribute a move; the LL hooks do that.
                self._observed_cursor_moves += 1
            unplaced = {}
            for hwnd, pid in value["visible"].items():
                if self._cannot_place(hwnd, pid):
                    if not self._coverless(hwnd, pid, value.get("window_details", {}).get(hwnd, {})):
                        unplaced[hwnd] = pid
                        self._note_unplaced(hwnd, pid)
                elif self._owns_live_pid(pid):
                    details = value.get("window_details", {}).get(hwnd, {})
                    if self._contained_cloak(hwnd, pid, details) or self._coverless(hwnd, pid, details):
                        continue
                    self._record_visible_event(hwnd, pid, hide_window, details)
                elif hwnd not in self._baseline["visible"]:
                    self._unowned_windows.add(hwnd)
            self._unplaced = unplaced
            self._current = value
            self._samples += 1

    def _contained_cloak(self, hwnd, pid, details):
        registration = self._parked.get(hwnd, {})
        receipt = registration.get("receipt", {})
        rect = details.get("rect", [])
        if (registration.get("pid") == pid and receipt.get("route") == "agent-bureau"
                and receipt.get("membershipVerified") is True
                and details.get("cloak", 0) & 2 and details.get("nativeContainment") is True):
            self._cloaked_observed.add(hwnd)
            return True
        if (registration.get("pid") == pid and receipt.get("route") == "agent-bureau"
                and receipt.get("registrationUntil", 0) >= time.time()
                and details.get("zeroOpacity") is True and details.get("nativeContainment") is True
                and len(rect) == 4):
            self._cloaked_observed.add(hwnd)
            return True
        if (registration.get("pid") == pid and receipt.get("route") == "agent-bureau"
                and receipt.get("offscreenRegistration") is True
                and receipt.get("registrationUntil", 0) >= time.time()
                and len(rect) == 4 and rect[:2] == [-32000, -32000]
                and rect[2] < -16000 and rect[3] < -16000
                and details.get("nativeContainment") is True):
            self._cloaked_observed.add(hwnd)
            return True
        contained = (registration.get("pid") == pid and receipt.get("route") == "agent-bureau"
            and receipt.get("cloaked") is True
            and (details.get("cloak", 0) != 0 or (receipt.get("taskbarRemovalPending") is True
                and receipt.get("registrationUntil", 0) >= time.time()
                and details.get("zeroOpacity") is True))
            and (details.get("extended_style", 0) & 0x08000000
                or (receipt.get("taskbarRemovalPending") is True and details.get("zeroOpacity") is True
                    and details.get("nativeContainment") is True))
            and (details.get("rect", [])[:2] == [-32000, -32000]
                or (receipt.get("taskbarRemovalPending") is True and details.get("zeroOpacity") is True)))
        if contained:
            self._cloaked_observed.add(hwnd)
        return bool(contained)

    def _coverless(self, hwnd, pid, details):
        """A window with no drawable area cannot cover, hide or receive a click, so it is contained, not
        a breach. A console child started by a process that has no console of its own (the Python
        kernel, the app backend) gets a ``PseudoConsoleWindow`` whose rect is 0x0x0x0 and which still
        reports IsWindowVisible; hiding it would also mutate a window that escaped nothing."""
        rect = (details or {}).get("rect") or []
        try:
            empty = len(rect) == 4 and (int(rect[2]) - int(rect[0]) <= 0
                or int(rect[3]) - int(rect[1]) <= 0)
        except (TypeError, ValueError):
            empty = False
        if empty:
            self._coverless_windows.add(hwnd)
            return True
        return False

    def _record_observed_visible_event(self, hwnd, pid, hide_window, details):
        """One bound observation for containment and visibility, including event callbacks."""
        with self._lock:
            if not self._contained_cloak(hwnd, pid, details):
                self._record_visible_event(hwnd, pid, hide_window, details)

    def _record_visible_event(self, hwnd, pid, hide_window, details=None):
        """Retain transient owned visibility without rescanning in a callback."""
        with self._lock:
            if details is not None and self._coverless(hwnd, pid, details):
                return
            if self._cannot_place(hwnd, pid):
                self._unplaced[hwnd] = pid  # until the next sample, which sees whether it is still there
                self._note_unplaced(hwnd, pid)
                return
            if not self._owns_live_pid(pid):
                self._unowned_windows.add(hwnd)
                return
            if hwnd not in self._new_windows:
                self._new_windows.add(hwnd)
                self._fail("new_owned_visible_input_window")
            hide_window(hwnd)
            if hwnd not in self._hidden:
                identity = {}
                try:
                    process = psutil.Process(pid)
                    process_name = process.name()
                    identity = {"processBirth": process.create_time(),
                                "parentPid": process.ppid()}
                    # Paths and executable/script basenames only. Never retain
                    # raw arguments, prompts, account data or terminal output.
                    lineage = []
                    for ancestor in [process, *process.parents()][:8]:
                        command = ancestor.cmdline()
                        lineage.append({'pid': ancestor.pid, 'name': ancestor.name(),
                            'birth': ancestor.create_time(), 'parentPid': ancestor.ppid(),
                            'program': Path(command[0]).name if command else None,
                            'scripts': [Path(value).name for value in command[1:] if
                                value.lower().endswith(('.py', '.mjs', '.js', '.ps1')) and
                                not any(char in value for char in ('\n', '\r'))]})
                    identity['lineage'] = lineage
                except psutil.Error:
                    process_name = None
                class_name = C.create_unicode_buffer(256)
                user = C.WinDLL("user32", use_last_error=True)
                user.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
                user.GetClassNameW(hwnd, class_name, len(class_name))
                self._containment_log.append({"pid": pid, "hwnd": hwnd,
                    "processName": process_name,
                    **identity,
                    "windowClass": class_name.value,
                    "action": "hide-and-fail", "elapsed_ms": round(
                        (time.monotonic() - self._started) * 1000, 2)})
                self._fail("owned_visible_input_window_hidden")
            self._hidden.add(hwnd)

    def _record_external_entry(self, line):
        try:
            entry = json.loads(line)
            pid = int(entry["pid"])
        except (ValueError, KeyError, TypeError):
            self._external_unattributed_entries += 1
            return
        if self._kinds.get(pid) == "agent":
            self._external_entries += 1
            self._fail("external_guard_hid_owned_window")
        else:
            self._external_unowned_entries += 1

    def _read_external_log(self):
        try:
            try:
                size = self.external_log.stat().st_size
            except FileNotFoundError:
                if self._log_offset:
                    self._fail("external_guard_log_removed")
                return
            if size == self._log_offset:  # looked at 100 times a second; opening it each time cost 4% of a core
                return
            with self.external_log.open("rb") as stream:
                stream.seek(0, 2)
                if stream.tell() < self._log_offset:
                    self._fail("external_guard_log_truncated")
                    return
                stream.seek(self._log_offset)
                data = stream.read(65537)
                self._log_offset = stream.tell()
            if len(data) > 65536:
                self._fail("external_guard_log_overflow")
                return
            lines = (self._log_remainder + data).split(b"\n")
            self._log_remainder = lines.pop()
            for line in lines:
                if not line.strip():
                    continue
                self._record_external_entry(line)
        except OSError:
            self._fail("external_guard_log_unreadable")

    def _run_shell(self):
        """Additional event + polling lane, never selects or activates Default."""
        desktop=None;hooks=[]
        try:
            u=C.WinDLL('user32',use_last_error=True);dwm=C.WinDLL('dwmapi')
            u.OpenDesktopW.argtypes=[W.LPCWSTR,W.DWORD,W.BOOL,W.DWORD];u.OpenDesktopW.restype=W.HANDLE
            u.SetThreadDesktop.argtypes=[W.HANDLE];u.SetThreadDesktop.restype=W.BOOL
            u.CloseDesktop.argtypes=[W.HANDLE]
            desktop=u.OpenDesktopW('Default',0,False,255)
            if not desktop or not u.SetThreadDesktop(desktop):raise RuntimeError('shell_guard_binding_failed')
            enum=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
            event=C.WINFUNCTYPE(None,W.HANDLE,W.DWORD,W.HWND,W.LONG,W.LONG,W.DWORD,W.DWORD)
            u.EnumDesktopWindows.argtypes=[W.HANDLE,enum,W.LPARAM];u.EnumDesktopWindows.restype=W.BOOL
            u.IsWindowVisible.argtypes=[W.HWND];u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
            u.IsWindow.argtypes=[W.HWND];u.IsWindow.restype=W.BOOL
            u.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)];u.ShowWindow.argtypes=[W.HWND,C.c_int]
            u.GetWindowLongPtrW.argtypes=[W.HWND,C.c_int];u.GetWindowLongPtrW.restype=C.c_ssize_t
            u.GetPropW.argtypes=[W.HWND,W.LPCWSTR];u.GetPropW.restype=W.HANDLE
            u.GetLayeredWindowAttributes.argtypes=[W.HWND,C.POINTER(W.DWORD),C.POINTER(W.BYTE),C.POINTER(W.DWORD)]
            dwm.DwmGetWindowAttribute.argtypes=[W.HWND,W.DWORD,C.c_void_p,W.DWORD]
            u.GetAncestor.argtypes=[W.HWND,W.UINT];u.GetAncestor.restype=W.HWND
            u.SetWinEventHook.argtypes=[W.DWORD,W.DWORD,W.HMODULE,event,W.DWORD,W.DWORD,W.DWORD];u.SetWinEventHook.restype=W.HANDLE
            u.UnhookWinEvent.argtypes=[W.HANDLE];u.GetForegroundWindow.restype=W.HWND
            u.PeekMessageW.argtypes=[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT,W.UINT]
            u.DispatchMessageW.argtypes=[C.POINTER(W.MSG)];u.DispatchMessageW.restype=C.c_ssize_t
            seen={}
            def inspect(hwnd):
                pid=W.DWORD();u.GetWindowThreadProcessId(hwnd,C.byref(pid))
                with self._lock:
                    unplaced=self._cannot_place(int(hwnd),pid.value)
                    if not unplaced and not self._owns_live_pid(pid.value):return
                    rect,cloak,alpha,flags=W.RECT(),W.DWORD(),W.BYTE(255),W.DWORD()
                    if not u.GetWindowRect(hwnd,C.byref(rect)):
                        if not u.IsWindow(hwnd):return
                        raise RuntimeError('shell_guard_bounds_failed')
                    if dwm.DwmGetWindowAttribute(hwnd,14,C.byref(cloak),4)<0:
                        if not u.IsWindow(hwnd):return
                        raise RuntimeError('shell_guard_cloak_failed')
                    layered=u.GetLayeredWindowAttributes(hwnd,None,C.byref(alpha),C.byref(flags))
                    details={'rect':[rect.left,rect.top,rect.right,rect.bottom],'cloak':cloak.value,
                        'zeroOpacity':bool(layered and flags.value&2 and alpha.value==0),
                        'extended_style':u.GetWindowLongPtrW(hwnd,-20),
                        'nativeContainment':bool(u.GetPropW(hwnd,'Neyvia.C11.Parked.OriginalProc'))}
                    if unplaced:
                        if not self._coverless(int(hwnd),pid.value,details):
                            seen[int(hwnd)]=self._shell_unplaced[int(hwnd)]=pid.value
                            self._note_unplaced(int(hwnd),pid.value)
                    elif not self._contained_cloak(int(hwnd),pid.value,details):
                        self._containment_log.append({'hwnd':int(hwnd),'pid':pid.value,
                            'action':'shell-visibility-diagnostic','observed':details,
                            'registered':copy.deepcopy(self._parked.get(int(hwnd)))})
                        self._record_visible_event(int(hwnd),pid.value,lambda h:u.ShowWindow(h,0),details)
            @event
            def on_event(_,kind,hwnd,obj,child,tid,at):
                try:
                    if hwnd and kind==3:
                        pid=W.DWORD();u.GetWindowThreadProcessId(hwnd,C.byref(pid))
                        if self._owns_live_pid(pid.value):self._fail('owned_shell_foreground_change')
                    elif hwnd and obj==0 and u.GetAncestor(hwnd,2)==hwnd and u.IsWindowVisible(hwnd):inspect(hwnd)
                except Exception:self._fail('shell_event_observation_failed')
            for kind in (3,0x8000,0x8002):
                hook=u.SetWinEventHook(kind,kind,None,on_event,0,0,0)
                if not hook:raise RuntimeError('shell_event_hook_failed')
                hooks.append(hook)
            @enum
            def each(hwnd,_):
                try:
                    if u.IsWindowVisible(hwnd):inspect(hwnd)
                except Exception:self._fail('shell_sample_observation_failed')
                return True
            msg=W.MSG()
            self._shell_ready.set()
            while True:
                for _ in range(64):
                    if not u.PeekMessageW(C.byref(msg),None,0,0,1):break
                    u.TranslateMessage(C.byref(msg));u.DispatchMessageW(C.byref(msg))
                seen.clear()
                if not u.EnumDesktopWindows(desktop,each,0):raise RuntimeError('shell_enumeration_failed')
                with self._lock:self._shell_unplaced=dict(seen)
                foreground=u.GetForegroundWindow();pid=W.DWORD()
                if foreground:
                    u.GetWindowThreadProcessId(foreground,C.byref(pid))
                    if self._owns_live_pid(pid.value):self._fail('owned_shell_foreground')
                self._shell_samples+=1
                if self._stop.is_set():break
                self._stop.wait(self.poll_ms/1000)
        except Exception as exc:self._fail(str(exc) if isinstance(exc,RuntimeError) else 'shell_guard_internal_error')
        finally:
            self._shell_ready.set()
            for hook in hooks:u.UnhookWinEvent(hook)
            if desktop:u.CloseDesktop(desktop)

    def _run(self):
        self._initial_log_offset = self._log_offset
        desktop = None
        hooks = []
        mouse_hook = None
        keyboard_hook = None
        try:
            if os.name != "nt":
                raise RuntimeError("windows_required")
            u = C.WinDLL("user32", use_last_error=True)
            k = C.WinDLL("kernel32", use_last_error=True)
            dwm = C.WinDLL("dwmapi")
            dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
            dwm.DwmGetWindowAttribute.restype = C.c_long
            # Binding precedes every observation and hook, on a window-free thread.
            u.OpenInputDesktop.argtypes = [W.DWORD, W.BOOL, W.DWORD]
            u.OpenInputDesktop.restype = W.HANDLE
            u.SetThreadDesktop.argtypes = [W.HANDLE]
            u.SetThreadDesktop.restype = W.BOOL
            u.CloseDesktop.argtypes = [W.HANDLE]
            desktop = u.OpenInputDesktop(0, False, 0x01 | 0x08 | 0x40 | 0x80)
            if not desktop and C.get_last_error() == 5:
                # Started while the PC is locked: the input desktop is Winlogon's. Watch Paul's own desktop by name.
                u.OpenDesktopW.argtypes = [W.LPCWSTR, W.DWORD, W.BOOL, W.DWORD]
                u.OpenDesktopW.restype = W.HANDLE
                desktop = u.OpenDesktopW("Default", 0, False, 0x01 | 0x08 | 0x40 | 0x80)
            if not desktop or not u.SetThreadDesktop(desktop):
                raise RuntimeError("input_desktop_binding_failed")

            enum_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
            event_type = C.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND,
                                      W.LONG, W.LONG, W.DWORD, W.DWORD)
            input_type = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, W.WPARAM, W.LPARAM)
            class MouseInput(C.Structure):
                _fields_ = [("pt", W.POINT), ("mouseData", W.DWORD),
                            ("flags", W.DWORD), ("time", W.DWORD),
                            ("dwExtraInfo", C.c_size_t)]
            class KeyboardInput(C.Structure):
                _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD),
                            ("flags", W.DWORD), ("time", W.DWORD),
                            ("dwExtraInfo", C.c_size_t)]
            u.EnumDesktopWindows.argtypes = [W.HANDLE, enum_type, W.LPARAM]
            u.EnumDesktopWindows.restype = W.BOOL
            u.IsWindowVisible.argtypes = [W.HWND]
            u.IsWindowVisible.restype = W.BOOL
            u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
            u.GetAncestor.argtypes, u.GetAncestor.restype = [W.HWND, W.UINT], W.HWND
            u.GetForegroundWindow.restype = W.HWND
            u.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
            u.IsWindow.argtypes, u.IsWindow.restype = [W.HWND], W.BOOL
            u.GetWindowRect.restype = W.BOOL
            u.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
            u.GetWindowLongPtrW.restype = C.c_ssize_t
            u.GetSystemMetrics.argtypes = [C.c_int]
            u.GetSystemMetrics.restype = C.c_int
            u.GetCursorPos.argtypes = [C.POINTER(W.POINT)]
            u.GetCursorPos.restype = W.BOOL
            u.ShowWindow.argtypes = [W.HWND, C.c_int]
            u.GetLayeredWindowAttributes.argtypes = [W.HWND, C.POINTER(W.DWORD), C.POINTER(W.BYTE), C.POINTER(W.DWORD)]
            u.GetLayeredWindowAttributes.restype = W.BOOL
            u.GetPropW.argtypes, u.GetPropW.restype = [W.HWND, W.LPCWSTR], W.HANDLE
            u.SetWinEventHook.argtypes = [W.DWORD, W.DWORD, W.HMODULE, event_type,
                                          W.DWORD, W.DWORD, W.DWORD]
            u.SetWinEventHook.restype = W.HANDLE
            u.UnhookWinEvent.argtypes = [W.HANDLE]
            u.SetWindowsHookExW.argtypes = [C.c_int, input_type, W.HINSTANCE, W.DWORD]
            u.SetWindowsHookExW.restype = W.HANDLE
            u.CallNextHookEx.argtypes = [W.HANDLE, C.c_int, W.WPARAM, W.LPARAM]
            u.CallNextHookEx.restype = C.c_ssize_t
            u.UnhookWindowsHookEx.argtypes = [W.HANDLE]
            u.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
            u.PeekMessageW.restype = W.BOOL
            u.TranslateMessage.argtypes = [C.POINTER(W.MSG)]
            u.DispatchMessageW.argtypes = [C.POINTER(W.MSG)]
            u.DispatchMessageW.restype = C.c_ssize_t
            k.GetModuleHandleW.argtypes = [W.LPCWSTR]
            k.GetModuleHandleW.restype = W.HMODULE

            class ProcessEntry(C.Structure):
                _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD),
                            ("th32ProcessID", W.DWORD), ("th32DefaultHeapID", C.c_size_t),
                            ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                            ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG),
                            ("dwFlags", W.DWORD), ("szExeFile", W.WCHAR * 260)]
            k.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
            k.CreateToolhelp32Snapshot.restype = W.HANDLE
            k.Process32FirstW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
            k.Process32NextW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
            k.CloseHandle.argtypes = [W.HANDLE]
            # The pass walks every process and every window on Paul's desktop: hundreds of microsecond calls. A WinDLL
            # call releases the GIL and takes it back each time, and with the backend's other threads busy every
            # take-back waits up to a switch interval: a pass took 0.3-1.5 s and each barrier waited for one (L9c).
            # These calls hold the GIL instead (PyDLL): the whole walk is a few milliseconds of one thread.
            hu = C.PyDLL("user32", use_last_error=True)
            hk = C.PyDLL("kernel32", use_last_error=True)
            hu.EnumDesktopWindows.argtypes, hu.EnumDesktopWindows.restype = [W.HANDLE, enum_type, W.LPARAM], W.BOOL
            hu.IsWindowVisible.argtypes, hu.IsWindowVisible.restype = [W.HWND], W.BOOL
            hu.GetWindowThreadProcessId.argtypes, hu.GetWindowThreadProcessId.restype = [W.HWND, C.POINTER(W.DWORD)], W.DWORD
            hu.IsWindow.argtypes, hu.IsWindow.restype = [W.HWND], W.BOOL
            hk.CreateToolhelp32Snapshot.argtypes, hk.CreateToolhelp32Snapshot.restype = [W.DWORD, W.DWORD], W.HANDLE
            hk.Process32FirstW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
            hk.Process32NextW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
            hk.CloseHandle.argtypes = [W.HANDLE]

            def process_parents():
                parents = light_pairs()
                if parents is not None:
                    return parents
                # Older Windows: this snapshot reads every thread on the PC (148 ms of CPU with 880 processes).
                handle = hk.CreateToolhelp32Snapshot(2, 0)
                if not handle or handle == C.c_void_p(-1).value:
                    return None
                parents = {}
                try:
                    entry = ProcessEntry()
                    entry.dwSize = C.sizeof(entry)
                    if not hk.Process32FirstW(handle, C.byref(entry)):
                        return None
                    while True:
                        parents[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                        if not hk.Process32NextW(handle, C.byref(entry)):
                            return parents if C.get_last_error() == 18 else None
                finally:
                    hk.CloseHandle(handle)

            def owned_processes():
                # A process snapshot taken while processes start and exit fast (End stopping an app's whole tree) can
                # fail once; a fresh snapshot then reads. Only a walk that keeps failing is a violation. Before, one
                # failed walk was sticky and ended this thread, so every later check also said input_guard_not_running
                # and all agents stopped until the backend restarted (L9c, 11 Nov).
                for attempt in range(4):
                    parents = process_parents()
                    if parents is not None:
                        break
                    with self._lock:
                        self._missed_samples["process_tree"] = self._missed_samples.get("process_tree", 0) + 1
                    time.sleep(0.005 * (attempt + 1))
                else:
                    raise RuntimeError("process_tree_observation_failed")
                self._own(parents)

            def vanished(hwnd, what):
                # The window was destroyed between the walk and this read: it is no longer on Paul's desktop, and
                # anything it showed meanwhile reached the show-event hook. A window that still exists and cannot be
                # read stays a violation (L9c: an Excel window closing mid-walk tripped the guard for good).
                if u.IsWindow(hwnd):
                    self._fail(what)
                    return False
                with self._lock:
                    self._missed_samples["window"] = self._missed_samples.get("window", 0) + 1
                return True

            def window_details(hwnd):
                """None when the window no longer exists."""
                rect, cloak, alpha, alpha_flags = W.RECT(), W.DWORD(), W.BYTE(255), W.DWORD()
                if not u.GetWindowRect(hwnd, C.byref(rect)) and vanished(hwnd, "window_bounds_observation_failed"):
                    return None
                if dwm.DwmGetWindowAttribute(hwnd, 14, C.byref(cloak), C.sizeof(cloak)) < 0 and vanished(hwnd, "window_cloak_observation_failed"):
                    return None
                extended = int(u.GetWindowLongPtrW(hwnd, -20))
                zero = bool(extended & 0x80000 and u.GetLayeredWindowAttributes(hwnd, None,
                    C.byref(alpha), C.byref(alpha_flags)) and alpha_flags.value & 2 and alpha.value == 0)
                return {"rect": [rect.left, rect.top, rect.right, rect.bottom],
                    "extended_style": extended, "cloak": int(cloak.value), "zeroOpacity": zero,
                    "nativeContainment": bool(u.GetPropW(hwnd, "Neyvia.C11.Parked.OriginalProc"))}

            def state():
                windows = {}
                details = {}
                @enum_type
                def each(hwnd, _):
                    if hu.IsWindowVisible(hwnd):
                        pid = W.DWORD()
                        if not hu.GetWindowThreadProcessId(hwnd, C.byref(pid)) and vanished(hwnd, "window_owner_observation_failed"):
                            return True
                        if self._kinds.get(int(pid.value)) not in (None, "person"):
                            read = window_details(hwnd)
                            if read is None:
                                return True  # gone: not in this sample
                            details[int(hwnd)] = read
                        windows[int(hwnd)] = int(pid.value)
                    return True
                if not hu.EnumDesktopWindows(desktop, each, 0):
                    raise RuntimeError("input_window_enumeration_failed_" + str(C.get_last_error()))
                foreground = u.GetForegroundWindow()
                foreground_pid = W.DWORD()
                if foreground and not u.GetWindowThreadProcessId(foreground, C.byref(foreground_pid)):
                    raise RuntimeError("foreground_owner_observation_failed")
                point = W.POINT()
                # A desktop transition may temporarily have no foreground
                # HWND. It is not an agent activation; hooks still attribute
                # the next foreground owner and all injected input.
                locked = False
                if not u.GetCursorPos(C.byref(point)):
                    error = C.get_last_error()
                    if error != 5:
                        raise RuntimeError("input_state_observation_failed_WinError_" + str(error))
                    # Access denied: the input desktop is the lock screen (Winlogon), so Paul's desktop is neither
                    # seen nor used. Keep the last cursor; windows, foreground and the hooks are still checked. This
                    # used to kill the guard thread, so a locked PC blocked every agent until the backend restarted.
                    locked = True
                    last = (self._current or self._baseline or {}).get("cursor") or [0, 0]
                    point.x, point.y = int(last[0]), int(last[1])
                ml, mt = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
                return {"visible": windows, "window_details": details,
                        "monitor_bounds": [ml, mt, ml + u.GetSystemMetrics(78), mt + u.GetSystemMetrics(79)],
                        "foreground": int(foreground or 0),
                        "foreground_pid": int(foreground_pid.value),
                        "cursor": [int(point.x), int(point.y)], "locked": locked}

            def record(value):
                self._record_state(value, lambda hwnd: u.ShowWindow(hwnd, 0))

            @event_type
            def on_event(_, event, hwnd, obj, child, tid, at):
                try:
                    if self._baseline is None or not hwnd:
                        return
                    pid = W.DWORD()
                    if not u.GetWindowThreadProcessId(hwnd, C.byref(pid)):
                        # A queued destroy notification may outlive the HWND.
                        return
                    if pid.value not in self._owned and pid.value not in self._known_event_pids:
                        owned_processes()
                        self._known_event_pids.add(pid.value)
                    if event == 3:
                        self._record_foreground(int(hwnd or 0), int(pid.value))
                    elif event in (0x8000, 0x8002) and obj == 0 and u.GetAncestor(hwnd, 2) == hwnd and u.IsWindowVisible(hwnd):
                        # It was visible when the event was handled; gone a moment later proves no containment, so it
                        # counts as shown (fail-closed), under its own name rather than an observation failure.
                        read = window_details(hwnd) or {}
                        self._record_observed_visible_event(int(hwnd), int(pid.value),
                            lambda window: u.ShowWindow(window, 0), read)
                except Exception:
                    self._fail("input_event_observation_failed")

            @input_type
            def on_mouse(code, message, data):
                try:
                    if code >= 0:
                        self._record_input("mouse", C.cast(data, C.POINTER(MouseInput)).contents.flags)
                except Exception:
                    self._fail("mouse_event_observation_failed")
                return u.CallNextHookEx(None, code, message, data)

            @input_type
            def on_keyboard(code, message, data):
                try:
                    if code >= 0:
                        event = C.cast(data, C.POINTER(KeyboardInput)).contents
                        target = W.DWORD(0)
                        if event.flags & 0x10:
                            u.GetWindowThreadProcessId(u.GetForegroundWindow(), C.byref(target))
                        self._record_input("keyboard", event.flags, event.dwExtraInfo, target.value)
                except Exception:
                    self._fail("keyboard_event_observation_failed")
                return u.CallNextHookEx(None, code, message, data)

            for event in (3, 0x8000, 0x8002):
                hook = u.SetWinEventHook(event, event, None, on_event, 0, 0, 0)
                if not hook:
                    raise RuntimeError("input_event_hook_failed")
                hooks.append(hook)
            mouse_hook = u.SetWindowsHookExW(14, on_mouse, k.GetModuleHandleW(None), 0)
            if not mouse_hook:
                raise RuntimeError("mouse_hook_failed_" + str(C.get_last_error()))
            keyboard_hook = u.SetWindowsHookExW(13, on_keyboard, k.GetModuleHandleW(None), 0)
            if not keyboard_hook:
                raise RuntimeError("keyboard_hook_failed_" + str(C.get_last_error()))
            self._hooks_ready = True
            k.GetConsoleWindow.restype = W.HWND
            self._own_console = k.GetConsoleWindow()
            owned_processes()
            record(state())
            self._known_event_pids.update(self._baseline["visible"].values())
            self._ready.set()
            message = W.MSG()
            tree_at = time.monotonic()
            while True:
                self._wake.clear()
                if self._rehook.is_set():
                    self._rehook.clear()
                    u.UnhookWindowsHookEx(mouse_hook)
                    u.UnhookWindowsHookEx(keyboard_hook)
                    mouse_hook = u.SetWindowsHookExW(14, on_mouse, k.GetModuleHandleW(None), 0)
                    keyboard_hook = u.SetWindowsHookExW(13, on_keyboard, k.GetModuleHandleW(None), 0)
                    if not mouse_hook or not keyboard_hook:
                        raise RuntimeError("input_hook_reinstall_failed")
                # A continuous WinEvent stream must not starve visibility
                # samples or queued proof barriers. Hooks stay enabled and
                # remaining notifications stay queued for the next pass.
                for _ in range(64):
                    if not u.PeekMessageW(C.byref(message), None, 0, 0, 1):break
                    u.TranslateMessage(C.byref(message))
                    u.DispatchMessageW(C.byref(message))
                    if self._stop.is_set():
                        break
                if self._tree_dirty.is_set() or time.monotonic() - tree_at >= .25:
                    owned_processes()
                    tree_at = time.monotonic()
                    self._tree_dirty.clear()
                record(state())
                self._read_external_log()
                while not self._requests.empty():
                    self._requests.get_nowait().set()
                if self._stop.is_set():
                    break
                # A proof barrier wakes the observer immediately; normal idle
                # polling still bounds window discovery without busy-spinning.
                self._wake.wait(self.poll_ms / 1000)
            # The close receipt covers final state, not only the last loop tick.
            for _ in range(1024):
                if not u.PeekMessageW(C.byref(message), None, 0, 0, 1):
                    break
                u.TranslateMessage(C.byref(message))
                u.DispatchMessageW(C.byref(message))
            owned_processes()
            record(state())
            self._read_external_log()
            if self._log_remainder.strip():
                # A concurrent writer may still be finishing an unrelated entry.
                self._external_unattributed_entries += 1
        except Exception as exc:
            reason = str(exc) if isinstance(exc, RuntimeError) else "input_guard_internal_error"
            self._fail(reason)
        finally:
            self._ready.set()
            while not self._requests.empty():
                self._requests.get_nowait().set()
            if desktop:
                for hook in hooks:
                    u.UnhookWinEvent(hook)
                if mouse_hook:
                    u.UnhookWindowsHookEx(mouse_hook)
                if keyboard_hook:
                    u.UnhookWindowsHookEx(keyboard_hook)
                u.CloseDesktop(desktop)
