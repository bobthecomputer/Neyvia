"""Private desktop and previsibility-contained fallback; never switches input.

The only GUI launch path uses CreateProcessW.lpDesktop and a kill-on-close job.
Private launch refuses brokers that may ignore lpDesktop. The explicit Bureau
route admits installed binaries only under new-job and hidden-HWND checks.
"""
from __future__ import annotations

import ctypes as C
import hashlib
from ctypes import wintypes as W
import os
from pathlib import Path
import shutil
import subprocess
import threading
import uuid


class DesktopIsolationError(RuntimeError):
    pass


# Chromium (Chrome, Edge, Electron apps such as VS Code) and WebView2 hosts decide on their own that a window nobody
# sees is "occluded" and stop drawing it. On Neyvia's hidden desktop every window is unseen, so without these switches
# the Preview pane got a grey or long-stale picture of the real app (L9: Edge never painted its page; with them its
# picture is ~30 ms old). WebView2 reads the same switches from WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS.
CHROMIUM_FAMILIES = frozenset({"chrome.exe", "msedge.exe", "code.exe", "cursor.exe", "antigravity.exe"})
KEEP_PAINTING_FEATURE = "CalculateNativeWinOcclusion"
KEEP_PAINTING_SWITCHES = ("--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding")


def keep_painting_args(args):
    """Chromium switches that keep a window on a desktop nobody looks at drawing, merged into any --disable-features
    already given (Chromium honours only one such switch). Returns a new list; order of other arguments is kept."""
    out, merged = [], False
    for value in (str(a) for a in args):
        if value.startswith("--disable-features="):
            features = [f for f in value.split("=", 1)[1].split(",") if f]
            if KEEP_PAINTING_FEATURE not in features:
                features.append(KEEP_PAINTING_FEATURE)
            value, merged = "--disable-features=" + ",".join(features), True
        out.append(value)
    if not merged:
        out.append("--disable-features=" + KEEP_PAINTING_FEATURE)
    out.extend(s for s in KEEP_PAINTING_SWITCHES if s not in out)
    return out


def keep_painting_env(env):
    """The same switches for any WebView2 host started on the hidden desktop (new Outlook, Teams, Neyvia itself)."""
    env = dict(env or {})
    current = env.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", ""))
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(keep_painting_args(current.split()))
    return env


class _STARTUPINFO(C.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR),
                ("lpTitle", W.LPWSTR), ("dwX", W.DWORD), ("dwY", W.DWORD),
                ("dwXSize", W.DWORD), ("dwYSize", W.DWORD), ("dwXCountChars", W.DWORD),
                ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
                ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
                ("lpReserved2", C.POINTER(W.BYTE)), ("hStdInput", W.HANDLE),
                ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]


class _PROCESSINFO(C.Structure):
    _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE),
                ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]


class _STARTUPINFOEX(C.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFO), ("lpAttributeList", C.c_void_p)]


class _BASICLIMIT(C.Structure):
    _fields_ = [("PerProcessUserTimeLimit", C.c_longlong), ("PerJobUserTimeLimit", C.c_longlong),
                ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", C.c_size_t),
                ("MaximumWorkingSetSize", C.c_size_t), ("ActiveProcessLimit", W.DWORD),
                ("Affinity", C.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]


class _IOLIMIT(C.Structure):
    _fields_ = [(name, C.c_ulonglong) for name in ("ReadOperationCount", "WriteOperationCount",
                "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _EXTLIMIT(C.Structure):
    _fields_ = [("BasicLimitInformation", _BASICLIMIT), ("IoInfo", _IOLIMIT),
                ("ProcessMemoryLimit", C.c_size_t), ("JobMemoryLimit", C.c_size_t),
                ("PeakProcessMemoryUsed", C.c_size_t), ("PeakJobMemoryUsed", C.c_size_t)]


class DesktopProcess:
    def __init__(self, kernel, handle, pid):
        self._kernel, self._handle, self.pid = kernel, handle, pid
        self.returncode = None
        self.job = None  # this launch's own nested job (AgentDesktop._launch): ending a session closes its descendants only

    def poll(self):
        if self.returncode is None:
            if self._kernel.WaitForSingleObject(self._handle, 0) == 0:
                code = W.DWORD()
                if not self._kernel.GetExitCodeProcess(self._handle, C.byref(code)):
                    raise C.WinError(C.get_last_error())
                self.returncode = int(code.value)
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is not None:
            return self.returncode
        milliseconds = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        result = self._kernel.WaitForSingleObject(self._handle, milliseconds)
        if result == 0x102:
            raise subprocess.TimeoutExpired(str(self.pid), timeout)
        if result != 0:
            raise C.WinError(C.get_last_error())
        return self.poll()

    def terminate(self):
        if self.job:
            if not self._kernel.TerminateJobObject(self.job, 1):
                raise C.WinError(C.get_last_error())
            return  # Job termination is asynchronous; wait() observes completion.
        if self.poll() is None and not self._kernel.TerminateProcess(self._handle, 1):
            raise C.WinError(C.get_last_error())

    kill = terminate

    def contains(self, pid):
        """A session can target its own launch job, including the processes that launch started."""
        if not self.job:
            return False
        handle = self._kernel.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            contained = W.BOOL()
            return bool(self._kernel.IsProcessInJob(handle, self.job, C.byref(contained)) and contained.value)
        finally:
            self._kernel.CloseHandle(handle)

    def close_handle(self):
        if self.job:
            self._kernel.CloseHandle(self.job)
            self.job = None
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None


class AgentDesktop:
    """Own private processes and an explicitly guarded hidden fallback."""
    DIRECT_FAMILIES = frozenset({
        "charmap.exe", "mmc.exe", "perfmon.exe", "msinfo32.exe", "git-gui.exe",
        "colorcpl.exe", "odbcad32.exe", "dxdiag.exe", "winword.exe", "excel.exe",
        "chrome.exe", "msedge.exe", "firefox.exe", "code.exe",
        "powershell_ise.exe", "mstsc.exe",
        "xournalpp.exe",
        "cursor.exe", "antigravity.exe",
    })
    def __init__(self, name=None, *, profile_root=None):
        if os.name != "nt":
            raise DesktopIsolationError("Agent desktop requires Windows")
        self.u = C.WinDLL("user32", use_last_error=True)
        self.k = C.WinDLL("kernel32", use_last_error=True)
        self._configure()
        station = self._object_name(self.u.GetProcessWindowStation())
        self.desktop_name = name or "Neyvia-C11-" + uuid.uuid4().hex
        if not self.desktop_name.startswith("Neyvia-C11-") or any(c in self.desktop_name for c in "\\/:\0"):
            raise DesktopIsolationError("Desktop name must be a fresh Neyvia-C11 name")
        self.name = station + "\\" + self.desktop_name
        self.profile_root = Path(profile_root or Path(__file__).resolve().parents[2] / ".agent_control").resolve()
        self.processes = []
        self._pinned_console_commands = {}
        self.fixtures = {}
        self.parked = None
        self._bound = {}
        self._lock = threading.RLock()
        existing = self.u.OpenDesktopW(self.desktop_name, 0, False, 1)
        if existing:
            self.u.CloseDesktop(existing)
            raise DesktopIsolationError("A private desktop must be freshly created, never reused")
        self.handle = self.u.CreateDesktopW(self.desktop_name, None, None, 0, 0xFF, None)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        self.job = None
        try:
            self._assert_private()
            self.job_name = "Local\\" + self.desktop_name + "-Job"
            self.job = self.k.CreateJobObjectW(None, self.job_name)
            if not self.job:
                raise C.WinError(C.get_last_error())
            limits = _EXTLIMIT()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            if not self.k.SetInformationJobObject(self.job, 9, C.byref(limits), C.sizeof(limits)):
                raise C.WinError(C.get_last_error())
        except BaseException:
            self.close()
            raise

    def _configure(self):
        signatures = {
            "CreateDesktopW": ([W.LPCWSTR, W.LPCWSTR, C.c_void_p, W.DWORD, W.DWORD, C.c_void_p], W.HANDLE),
            "CloseDesktop": ([W.HANDLE], W.BOOL), "OpenInputDesktop": ([W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            "OpenDesktopW": ([W.LPCWSTR, W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            "GetProcessWindowStation": ([], W.HANDLE), "GetThreadDesktop": ([W.DWORD], W.HANDLE),
            "SetThreadDesktop": ([W.HANDLE], W.BOOL),
            "GetUserObjectInformationW": ([W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)], W.BOOL),
            "GetWindowThreadProcessId": ([W.HWND, C.POINTER(W.DWORD)], W.DWORD),
            "GetAncestor": ([W.HWND, W.UINT], W.HWND),
            "GetWindowTextW": ([W.HWND, W.LPWSTR, C.c_int], C.c_int),
            "GetClassNameW": ([W.HWND, W.LPWSTR, C.c_int], C.c_int),
            "IsWindowVisible": ([W.HWND], W.BOOL), "PostMessageW": ([W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(self.u, name); fn.argtypes = args; fn.restype = result
        for name, args, result in (
            ("GetCurrentThreadId", [], W.DWORD), ("CreateJobObjectW", [C.c_void_p, W.LPCWSTR], W.HANDLE),
            ("CloseHandle", [W.HANDLE], W.BOOL),
            ("SetInformationJobObject", [W.HANDLE, C.c_int, C.c_void_p, W.DWORD], W.BOOL),
            ("AssignProcessToJobObject", [W.HANDLE, W.HANDLE], W.BOOL),
            ("OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            ("IsProcessInJob", [W.HANDLE, W.HANDLE, C.POINTER(W.BOOL)], W.BOOL),
            ("TerminateJobObject", [W.HANDLE, W.UINT], W.BOOL),
            ("TerminateProcess", [W.HANDLE, W.UINT], W.BOOL),
            ("ResumeThread", [W.HANDLE], W.DWORD),
            ("WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD),
            ("GetExitCodeProcess", [W.HANDLE, C.POINTER(W.DWORD)], W.BOOL),
            ("CreateProcessW", [W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL, W.DWORD,
                                C.c_void_p, W.LPCWSTR, C.POINTER(_STARTUPINFO), C.POINTER(_PROCESSINFO)], W.BOOL),
        ):
            fn = getattr(self.k, name); fn.argtypes = args; fn.restype = result

    def _object_name(self, handle):
        buffer = C.create_unicode_buffer(256); needed = W.DWORD()
        if not handle or not self.u.GetUserObjectInformationW(handle, 2, buffer, C.sizeof(buffer), C.byref(needed)):
            raise C.WinError(C.get_last_error())
        return buffer.value

    def _assert_private(self):
        if not self.handle:
            raise DesktopIsolationError("Agent desktop is closed")
        current = self.u.OpenInputDesktop(0, False, 1)
        if not current:
            error = C.get_last_error()
            if error == 5:
                # Access denied: the input desktop is Winlogon's secure desktop (lock screen or a UAC prompt). The
                # agent desktop is ours and always opens, so it is not the input desktop: isolation holds. Refusing
                # here stopped every launch while Paul's PC was locked, the time agents most often work.
                return
            raise DesktopIsolationError("Cannot verify input desktop: WinError " + str(error))
        try:
            if self._object_name(current).casefold() == self.desktop_name.casefold():
                raise DesktopIsolationError("Agent desktop must never be the input desktop")
        finally:
            self.u.CloseDesktop(current)

    def bind_thread(self):
        """Call on a fresh thread before creating COM/UIA objects or windows."""
        with self._lock:
            self._assert_private()
            thread = self.k.GetCurrentThreadId()
            previous = self.u.GetThreadDesktop(thread)
            if self._object_name(previous) == self.desktop_name:
                return self.name
            if not self.u.SetThreadDesktop(self.handle):
                raise DesktopIsolationError("Cannot bind CUA thread before COM: " + str(C.WinError(C.get_last_error())))
            self._bound[thread] = previous
            return self.name

    def restore_thread(self):
        with self._lock:
            thread = self.k.GetCurrentThreadId()
            previous = self._bound.get(thread)
            if previous and not self.u.SetThreadDesktop(previous):
                raise C.WinError(C.get_last_error())
            self._bound.pop(thread, None)

    def owns(self, hwnd):
        if not self.handle:
            return False
        root = self.u.GetAncestor(int(hwnd), 2)
        if not root:
            return False
        if self.parked and int(root) in self.parked.receipts:
            pid = W.DWORD()
            self.u.GetWindowThreadProcessId(root, C.byref(pid))
            return self.owns_pid(pid.value) and int(pid.value) == self.parked.receipts[int(root)]["pid"]
        try:
            # GetThreadDesktop of a foreign process can return a handle that is
            # not valid in this process. Enumeration uses our real HDESK and
            # confirms the same boundary without relying on foreign handles.
            self._assert_private()
            found = []
            callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
            @callback_type
            def visit(candidate, unused):
                if int(candidate) == int(root):
                    pid = W.DWORD()
                    self.u.GetWindowThreadProcessId(candidate, C.byref(pid))
                    found.append(int(pid.value))
                    return False
                return True
            self.u.EnumDesktopWindows.argtypes = [W.HANDLE, callback_type, W.LPARAM]
            self.u.EnumDesktopWindows.restype = W.BOOL
            self.u.EnumDesktopWindows(self.handle, visit, 0)
            return len(found) == 1 and self.owns_pid(found[0])
        except (OSError, DesktopIsolationError):
            return False

    def owns_pid(self, pid):
        if not self.job:
            return False
        process = self.k.OpenProcess(0x1000, False, int(pid))
        if not process:
            return False
        try:
            contained = W.BOOL()
            return bool(self.k.IsProcessInJob(process, self.job, C.byref(contained)) and contained.value)
        finally:
            self.k.CloseHandle(process)

    def register_fixture(self, hwnd, path, token):
        """Bind a disposable target to an already independently owned HWND.

        A caller cannot use this to adopt a broker or a user's window. Ownership
        must already follow the suspended-launch job and desktop boundary.
        """
        import re
        target = Path(path).resolve()
        if (not re.fullmatch(r"[a-f0-9]{32}", token) or token not in str(target)
                or not target.is_relative_to(self.profile_root) or not target.exists()
                or not self.owns(int(hwnd))):
            raise DesktopIsolationError("Disposable target lacks path, token or independent window ownership")
        pid = W.DWORD()
        self.u.GetWindowThreadProcessId(int(hwnd), C.byref(pid))
        title = C.create_unicode_buffer(1024)
        self.u.GetWindowTextW(int(hwnd), title, len(title))
        if token not in title.value:
            # Only a new job-owned HWND is relabelled; existing windows can
            # never reach here. Utilities have no document title of their own.
            self.u.SetWindowTextW.argtypes = [W.HWND, W.LPCWSTR]
            self.u.SetWindowTextW.restype = W.BOOL
            if not self.u.SetWindowTextW(int(hwnd), title.value + " [" + token + "]"):
                raise DesktopIsolationError("Owned fixture title could not be labelled")
            self.u.GetWindowTextW(int(hwnd), title, len(title))
        if token not in title.value:
            raise DesktopIsolationError("Disposable target token was not observed in the new window title")
        stat = target.stat()
        receipt = {"hwnd": int(hwnd), "pid": int(pid.value), "path": str(target),
                   "token": token, "title": title.value,
                   "fileIdentity": [stat.st_dev, stat.st_ino, stat.st_ctime_ns]}
        self.fixtures[int(hwnd)] = receipt
        return receipt

    def disposable_target(self, hwnd):
        receipt = self.fixtures.get(int(hwnd))
        if not receipt or not self.owns(int(hwnd)):
            return None
        pid = W.DWORD()
        self.u.GetWindowThreadProcessId(int(hwnd), C.byref(pid))
        try:
            stat = Path(receipt["path"]).stat()
        except OSError:
            return None
        if (int(pid.value) != receipt["pid"] or
                [stat.st_dev, stat.st_ino, stat.st_ctime_ns] != receipt["fileIdentity"]):
            return None
        return receipt

    def windows(self):
        self._assert_private()
        result = []
        callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        @callback_type
        def visit(hwnd, unused):
            pid = W.DWORD(); thread = self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
            title = C.create_unicode_buffer(512); cls = C.create_unicode_buffer(256)
            self.u.GetWindowTextW(hwnd, title, len(title)); self.u.GetClassNameW(hwnd, cls, len(cls))
            result.append({"windowId": str(int(hwnd)), "hwnd": int(hwnd), "pid": int(pid.value),
                           "threadId": int(thread), "title": title.value, "className": cls.value,
                           "visible": bool(self.u.IsWindowVisible(hwnd)), "desktop": self.name})
            return True
        self.u.EnumDesktopWindows.argtypes = [W.HANDLE, callback_type, W.LPARAM]
        self.u.EnumDesktopWindows.restype = W.BOOL
        C.set_last_error(0)
        if not self.u.EnumDesktopWindows(self.handle, visit, 0) and C.get_last_error():
            raise C.WinError(C.get_last_error())
        if self.parked:
            result.extend(self.parked.windows())
        return result

    def admit_pinned_console(self, argv, expected_sha256):
        """Host-only admission of a reviewed console command; never exposed to models."""
        executable = Path(argv[0]).resolve()
        if not executable.is_relative_to(self.profile_root) or not executable.is_file():
            raise DesktopIsolationError("Pinned console executable must be task-local")
        with executable.open('rb') as source:
            actual = hashlib.file_digest(source, 'sha256').hexdigest()
        if actual != expected_sha256:
            raise DesktopIsolationError("Pinned console executable hash changed")
        self._pinned_console_commands[tuple(str(a) for a in argv)] = expected_sha256

    def admit_owner_program(self, executable):
        """Paul chose this program himself (Open in Preview on an .exe: an installer, a game build): admit exactly that
        file, opened bare, pinned by hash like a reviewed console command. Brokered/Store apps are still refused."""
        executable = Path(str(executable)).resolve()
        if executable.suffix.casefold() != ".exe" or not executable.is_file() or executable.stat().st_size == 0:
            raise DesktopIsolationError("Open in Preview needs a program file (.exe) on this PC")
        if "windowsapps" in str(executable).casefold():
            raise DesktopIsolationError("Store apps start through a broker and cannot be kept on the hidden desktop")
        with executable.open('rb') as source:
            pin = hashlib.file_digest(source, 'sha256').hexdigest()
        self._pinned_console_commands[(str(executable),)] = pin
        return str(executable)

    def admit_craft_gui(self, argv, root=None):
        """Host-only admission of a linked Craft app's own GUI (<app>.exe beside the linked <app>-cli.exe).
        Arguments must be task-local files; the executable hash is pinned like a reviewed console command."""
        from .craft_apps import APPS, window_program
        executable = Path(argv[0]).resolve()
        app = executable.stem.casefold()
        if app == "artcraft":  # the suite's IDE: only the person's linked copy, opened bare (no arguments)
            from .craft_gui import artcraft_exe
            linked = artcraft_exe(root)[0]
            if linked is None or linked.resolve() != executable or len(argv) != 1:
                raise DesktopIsolationError("ArtCraft must be the linked artcraft.exe, opened without arguments")
        elif app not in APPS or executable.suffix.casefold() != ".exe":
            raise DesktopIsolationError("Not a Craft app GUI executable")
        elif window_program(app, root).resolve() != executable or not executable.is_file():
            raise DesktopIsolationError("Craft GUI must sit beside the linked " + app + "-cli.exe")
        for value in argv[1:]:
            if not Path(str(value)).resolve().is_relative_to(self.profile_root):
                raise DesktopIsolationError("Craft GUI arguments must be task-local files")
        with executable.open('rb') as source:
            pin = hashlib.file_digest(source, 'sha256').hexdigest()
        self._pinned_console_commands[(str(executable), *(str(a) for a in argv[1:]))] = pin
        return str(executable)

    def _validate_launch(self, argv, *, bureau=False):
        if not argv:
            raise DesktopIsolationError("Executable is required")
        executable = Path(argv[0])
        if not executable.is_absolute() or not executable.is_file():
            raise DesktopIsolationError("Launch requires an installed absolute executable")
        base = executable.name.casefold()
        pin = self._pinned_console_commands.get(tuple(str(a) for a in argv))
        if pin and not bureau:
            with executable.open('rb') as source:
                if hashlib.file_digest(source, 'sha256').hexdigest() != pin:
                    raise DesktopIsolationError("Pinned console executable hash changed")
            return str(executable)
        if bureau and base in {"mspaint.exe", "calculatorapp.exe", "notepad.exe", "photos.exe", "snippingtool.exe", "windowsterminal.exe", "explorer.exe"}:
            # Actual installed x64 binaries, never app-execution aliases. A
            # suspended new process is inside our job before the CBT hook runs.
            if executable.stat().st_size == 0:
                raise DesktopIsolationError("Bureau requires the installed executable, not a broker alias")
            if base == "explorer.exe":
                targets = [str(a)[3:] for a in argv[1:] if str(a).startswith('/n,')]
                if len(targets) != 1 or '/separate' not in [str(a).casefold() for a in argv[1:]]:
                    raise DesktopIsolationError("Explorer requires /n,<disposable folder> and a separate process")
                import re
                folder = Path(targets[0]).resolve()
                if not folder.is_dir() or not folder.is_relative_to(self.profile_root) or not re.search(r'[a-f0-9]{32}', folder.name):
                    raise DesktopIsolationError("Explorer requires a token-named task-local folder")
            if base == "notepad.exe":
                # /newWindow behavior varies between inbox versions. Preserve
                # any existing Notepad window by declining this instance route.
                import psutil
                if any(p.info['name'] and p.info['name'].casefold() == 'notepad.exe'
                       for p in psutil.process_iter(['name'])):
                    raise DesktopIsolationError("Existing Notepad instance: explicit new-window route has not been proven")
            return str(executable)
        if "windowsapps" in str(executable).casefold() or base in {
            "explorer.exe", "control.exe", "taskmgr.exe", "calc.exe", "notepad.exe",
            "applicationframehost.exe", "runtimebroker.exe", "mspaint.exe", "dfrgui.exe", "powerpnt.exe",
        }:
            raise DesktopIsolationError("Brokered or singleton app cannot be proven private; launch refused")
        # Neyvia's own test programs (scripts/prove_c11_*.py) run only when a test asks for them, never in the app.
        probe = (os.environ.get("NEYVIA_CUA_TEST_PROBES") == "1" and base.endswith("probe.exe")
                 and executable.resolve().is_relative_to(self.profile_root))
        if base not in self.DIRECT_FAMILIES and not probe:
            raise DesktopIsolationError("Unknown executable family has no verified private launch route")
        flags = [str(a).casefold() for a in argv[1:]]
        if base in {"winword.exe", "excel.exe"} and "/x" not in flags:
            raise DesktopIsolationError("Office requires /x for an independent instance")
        if base in {"chrome.exe", "msedge.exe", "code.exe", "firefox.exe", "cursor.exe", "antigravity.exe"}:
            profile = None
            for index, value in enumerate(argv[1:], 1):
                if str(value).startswith("--user-data-dir="):
                    profile = str(value).split("=", 1)[1]
                elif str(value) in {"--user-data-dir", "-profile"} and index + 1 < len(argv):
                    profile = argv[index + 1]
            if not profile or not Path(profile).resolve().is_relative_to(self.profile_root):
                raise DesktopIsolationError(f"Create a fresh profile directory under {self.profile_root} and pass its absolute path with --user-data-dir (Firefox: -profile).")
            if not Path(profile).is_dir():
                raise DesktopIsolationError("Disposable profile directory must be created before launch")
            if base == "firefox.exe" and "-no-remote" not in flags:
                raise DesktopIsolationError("Firefox requires -no-remote")
        return str(executable)

    def private_notepad(self, argv):
        """Stage the installed classic editor outside Windows' path-filtered Store redirect.

        No registry or app-alias settings change. Only byte-identical copies of the
        installed Windows binary and its MUI resources are admitted, under this job.
        """
        source = Path(argv[0]).resolve() if argv else Path()
        windows = Path(os.environ.get("WINDIR", "C:/Windows")).resolve()
        if source.name.casefold() != "notepad.exe" or source not in {
                windows / "notepad.exe", windows / "System32/notepad.exe", windows / "SysWOW64/notepad.exe"}:
            return argv
        if not source.is_file() or source.stat().st_size < 100_000:
            raise DesktopIsolationError("Installed classic Notepad is unavailable; a Store alias cannot run on the private desktop")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        staged = self.profile_root / "private-notepad" / digest / "notepad.exe"
        import winreg
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\notepad.exe")
        except FileNotFoundError:
            key = None
        if key is not None:
            with key:
                def value(handle, name, default=None):
                    try: return winreg.QueryValueEx(handle, name)[0]
                    except FileNotFoundError: return default
                if value(key, "Debugger") or value(key, "AppExecutionAliasRedirect", 0):
                    raise DesktopIsolationError("Notepad has a global execution redirect; private launch refused")
                for index in range(winreg.QueryInfoKey(key)[0]):
                    with winreg.OpenKey(key, winreg.EnumKey(key, index)) as child:
                        path = value(child, "FilterFullPath")
                        applies = not value(key, "UseFilter", 0) or not path or Path(path).resolve() == staged.resolve()
                        if applies and (value(child, "Debugger") or value(child, "AppExecutionAliasRedirect", 0)):
                            raise DesktopIsolationError("Notepad redirect would affect the private copy; launch refused")
        staged.parent.mkdir(parents=True, exist_ok=True)
        resources = [(source, staged), *((resource, staged.parent / resource.parent.name / resource.name)
                                        for resource in source.parent.glob("*/notepad.exe.mui"))]
        for original, destination in resources:
            expected = hashlib.sha256(original.read_bytes()).hexdigest()
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original, destination)
            if hashlib.sha256(destination.read_bytes()).hexdigest() != expected:
                raise DesktopIsolationError("Private Notepad copy changed; preserving it and refusing launch")
        command = [str(staged), *argv[1:]]
        self._pinned_console_commands[tuple(command)] = digest
        return command

    def launch_policy(self, argv):
        """Expose the fallback ladder as gates; no tier can silently show an app."""
        ladder = [
            {"tier": 0, "route": "agent-desktop", "status": "eligible", "requires": "private HWND and own job proof"},
            {"tier": 1, "route": "agent-bureau", "status": "native_preflight_required", "allowed": False,
             "requires": "maintained task-local library, previsibility ownership, verified noncurrent desktop membership"},
            {"tier": 2, "route": "needs-permission", "allowed": False,
             "requires": "Both containment layers failed; no visible launch in this session"},
        ]
        try:
            argv = self.private_notepad([str(a) for a in argv])
            executable = self._validate_launch([str(a) for a in argv])
            return {"allowed": True, "status": "eligible", "route": "agent-desktop",
                    "executable": executable, "fallbackLadder": ladder}
        except DesktopIsolationError as exc:
            ladder[0].update(status="refused", allowed=False, reason=str(exc))
            return {"allowed": False, "status": "needs-permission", "permissionRequired": True,
                    "appKey": Path(str(argv[0])).name.casefold() if argv else "unknown", "route": None,
                    "reason": str(exc), "fallbackLadder": ladder}

    def launch_parked(self, argv, cwd=None, *, env=None, guard, dll_path):
        """Explicit fallback; broker routes fail before CreateProcess is called."""
        from .cua_parked import ParkedContainment, require_x64
        with self._lock:
            argv = [str(value) for value in argv]
            executable = self._validate_launch(argv)
            require_x64(executable)
            if self.parked is None:
                self.parked = ParkedContainment(self, guard, dll_path)
            elif self.parked.guard is not guard:
                raise DesktopIsolationError("Parked route cannot change its attribution owner")
            return self._launch(argv, cwd, env=env, parked=True)

    def launch_bureau(self, argv, cwd=None, *, env=None, guard, dll_path, vda_path=None):
        """Start hidden before resume, then admit only verified Bureau HWNDs."""
        from .cua_bureau import BureauDesktop
        from .cua_parked import require_x64
        with self._lock:
            argv = [str(value) for value in argv]
            executable = self._validate_launch(argv, bureau=True)
            require_x64(executable)
            if self.parked is None:
                self.parked = BureauDesktop(self, guard, dll_path, vda_path=vda_path)
            elif not isinstance(self.parked, BureauDesktop) or self.parked.guard is not guard:
                raise DesktopIsolationError("Bureau route cannot replace another containment owner")
            return self._launch(argv, cwd, env=env, parked=True)

    def launch(self, argv, cwd=None, *, env=None):
        return self._launch(argv, cwd, env=env, parked=False)

    def launch_stdio(self, argv, *, cwd=None, env=None, expected_sha256, **options):
        """Pinned helper with pipes, explicit private desktop and pre-resume job.

        Never rely on a console-hidden Popen to select the desktop. Inherit only
        the three child pipe handles, not other chats' handles or desktop leases.
        """
        import msvcrt
        if any(options.get(name) != subprocess.PIPE for name in ("stdin", "stdout", "stderr")):
            raise DesktopIsolationError("Private stdio requires three owned pipes")
        executable = Path(argv[0]).resolve()
        with executable.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256:
                raise DesktopIsolationError("Private helper digest changed")
        with self._lock:
            self._assert_private()
            self._pinned_console_commands[tuple(str(a) for a in argv)] = expected_sha256
            pipes = [os.pipe() for _ in range(3)]
            child_fds = [pipes[0][0], pipes[1][1], pipes[2][1]]
            parent_fds = [pipes[0][1], pipes[1][0], pipes[2][0]]
            try:
                handles = [msvcrt.get_osfhandle(fd) for fd in child_fds]
                for fd in child_fds:
                    os.set_inheritable(fd, True)
                process = self._launch(argv, cwd, env=env, stdio_handles=handles)
                process.stdin, process.stdout, process.stderr = [os.fdopen(fd, mode, buffering=0)
                    for fd, mode in zip(parent_fds, ("wb", "rb", "rb"))]
                return process
            except BaseException:
                for fd in parent_fds:
                    os.close(fd)
                raise
            finally:
                for fd in child_fds:
                    os.close(fd)

    def _launch(self, argv, cwd=None, *, env=None, parked=False, stdio_handles=None):
        with self._lock:
            self._assert_private()
            argv = [str(a) for a in argv]
            if not parked:
                argv = self.private_notepad(argv)
            executable = self._validate_launch(argv, bureau=parked and hasattr(self.parked, 'library'))
            # Every window here is unseen by design: keep Chromium/WebView2 drawing so the live picture is current.
            if Path(executable).name.casefold() in CHROMIUM_FAMILIES:
                argv = [argv[0], *keep_painting_args(argv[1:])]
            env = keep_painting_env(env)
            command = C.create_unicode_buffer(subprocess.list2cmdline(argv))
            startup = _STARTUPINFO(); startup.cb = C.sizeof(startup)
            startup.lpDesktop = self.parked.input_name if parked else self.name
            startup.dwFlags = 1 | 0x80; startup.wShowWindow = 0 if parked or stdio_handles else 4
            process = _PROCESSINFO()
            environment = None
            if env is not None:
                values = {**os.environ, **env}
                environment = C.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted(values.items())) + "\0\0")
            # Suspended until assigned to our job: descendants cannot escape containment.
            flags = 0x08000000 | 0x00000004 | 0x00000400
            flags |= getattr(self, "_owned_debug_creation_flags", 0)  # Owned creator-thread REA tracing only.
            attributes = None
            if stdio_handles:
                startup.dwFlags |= 0x100  # STARTF_USESTDHANDLES
                startup.hStdInput, startup.hStdOutput, startup.hStdError = stdio_handles
                extended = _STARTUPINFOEX(); extended.StartupInfo = startup
                extended.StartupInfo.cb = C.sizeof(extended)
                size = C.c_size_t()
                initialize = self.k.InitializeProcThreadAttributeList
                initialize.argtypes = [C.c_void_p, W.DWORD, W.DWORD, C.POINTER(C.c_size_t)]
                update = self.k.UpdateProcThreadAttribute
                update.argtypes = [C.c_void_p, W.DWORD, C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p]
                self.k.DeleteProcThreadAttributeList.argtypes = [C.c_void_p]
                initialize(None, 1, 0, C.byref(size))
                attributes = C.create_string_buffer(size.value)
                if not initialize(attributes, 1, 0, C.byref(size)):
                    raise C.WinError(C.get_last_error())
                handles = (W.HANDLE * len(stdio_handles))(*stdio_handles)
                extended.lpAttributeList = C.cast(attributes, C.c_void_p)
                if not update(attributes, 0, 0x20002, handles, C.sizeof(handles), None, None):
                    self.k.DeleteProcThreadAttributeList(attributes)
                    raise C.WinError(C.get_last_error())
                startup_pointer = C.cast(C.byref(extended), C.POINTER(_STARTUPINFO))
                flags |= 0x00080000  # EXTENDED_STARTUPINFO_PRESENT
            else:
                startup_pointer = C.byref(startup)
            try:
                if not self.k.CreateProcessW(executable, command, None, None, bool(stdio_handles), flags,
                                             environment, str(cwd) if cwd else None, startup_pointer, C.byref(process)):
                    raise C.WinError(C.get_last_error())
            finally:
                if attributes is not None:
                    self.k.DeleteProcThreadAttributeList(attributes)
            owned = DesktopProcess(self.k, process.hProcess, int(process.dwProcessId))
            owned.argv = tuple(argv)
            try:
                if not self.k.AssignProcessToJobObject(self.job, process.hProcess):
                    raise DesktopIsolationError("Private launch cannot be contained in its job: " + str(C.WinError(C.get_last_error())))
                # Each launch also owns a nested job, so ending one session closes
                # that app's descendants without affecting another agent's work.
                launch_job = self.k.CreateJobObjectW(None, None)
                limits = _EXTLIMIT()
                limits.BasicLimitInformation.LimitFlags = 0x2000
                if (not launch_job or not self.k.SetInformationJobObject(launch_job, 9, C.byref(limits), C.sizeof(limits))
                        or not self.k.AssignProcessToJobObject(launch_job, process.hProcess)):
                    if launch_job:
                        self.k.CloseHandle(launch_job)
                    raise DesktopIsolationError("Cannot establish the session-owned process job")
                owned.job = launch_job
                if parked:
                    self.parked.before_resume(owned)
                if self.k.ResumeThread(process.hThread) == 0xFFFFFFFF:
                    raise C.WinError(C.get_last_error())
                self.processes.append(owned)
                return owned
            except BaseException:
                owned.terminate(); owned.wait(3); owned.close_handle()
                raise
            finally:
                self.k.CloseHandle(process.hThread)

    def close(self):
        """Close only owned job processes; leave live-thread desktop handles safe."""
        with self._lock:
            if self.handle and not self.parked:
                # Bureau enumeration performs admission. Cleanup must never
                # acquire a new lease, register a view, or retry a failed move.
                # The job below owns and terminates all fallback processes.
                try:
                    for window in self.windows():
                        if self.owns_pid(window["pid"]):
                            self.u.PostMessageW(window["hwnd"], 0x10, 0, 0)
                except (OSError, DesktopIsolationError):
                    pass
            if self.job:
                self.k.TerminateJobObject(self.job, 0)
                self.k.CloseHandle(self.job); self.job = None
            for process in self.processes:
                try:
                    process.wait(3)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                process.close_handle()
            self.processes.clear()
            if self.parked:
                self.parked.close()
                self.parked = None
            closed = True
            if self.handle:
                closed = bool(self.u.CloseDesktop(self.handle))
                if closed:
                    self.handle = None
            return {"desktop": self.name, "handleClosed": closed, "boundThreadCount": len(self._bound)}

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()
